"""Supervised task orchestration over the existing authority and runner.

The web launcher does not construct this controller or a Broker transport.
Controlled tests may explicitly inject one through FastAPI dependency overrides.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass

from synai.intelligence.worker_async import run_worker_call
from synai.intelligence.worker_protocol import WorkerError
from synai.web.distributed import DistributedError
from synai.web.task_authority import PRE_ADMISSION_STATES, TERMINAL_STATES
from synai.web.task_lifecycle import ProductionTaskRunner, QueuedExecutionBlocked
from synai.web.task_views import _owned_task


_logger = logging.getLogger(__name__)


@dataclass
class _Run:
    command: str
    cancellation: threading.Event
    task: asyncio.Task[None]


class ProductionTaskController:
    def __init__(self, runner: ProductionTaskRunner) -> None:
        self.runner = runner
        self.tasks = runner.tasks
        self.running: dict[str, _Run] = {}
        self.run_lock = asyncio.Lock()
        self.recovery_task: asyncio.Task[None] | None = None

    def activate(self) -> None:
        if self.recovery_task is None:
            self._recover()
            self.recovery_task = asyncio.create_task(self._recovery_loop())

    def _recover(self) -> None:
        self.tasks.recover_after_restart()
        with self.tasks.database.connect() as connection:
            rows = connection.execute(
                "SELECT t.task_id, t.state, t.owner_id, t.owner_expires_at, t.failure_code, "
                "EXISTS(SELECT 1 FROM production_task_events e WHERE e.event_key = "
                "'task-command:' || t.task_id || ':prepare') AS prepare_requested, "
                "EXISTS(SELECT 1 FROM production_task_events e WHERE e.event_key = "
                "'task-command:' || t.task_id || ':execute') AS execute_requested, "
                "EXISTS(SELECT 1 FROM production_task_events e WHERE e.event_key = "
                "'task-command:' || t.task_id || ':reserve_execution') AS execute_reserved, "
                "EXISTS(SELECT 1 FROM production_task_events e WHERE e.event_key = "
                "'task-command:' || t.task_id || ':cancel') AS cancel_requested "
                "FROM production_tasks t WHERE t.state IN "
                "('created', 'snapshot_bound', 'context_ready', 'planned', 'awaiting_approval', 'approved')",
            ).fetchall()
        for row in rows:
            task_id = row["task_id"]
            if row["failure_code"] == "worker_cleanup_unresolved" and row["owner_id"] is None:
                try:
                    self.runner.recover_worker_custody(task_id)
                except (WorkerError, DistributedError):
                    _logger.warning("Production task worker custody remains unresolved for %s", task_id)
                continue
            if task_id in self.running or row["owner_id"] is not None or row["failure_code"] == "worker_cleanup_unresolved":
                continue
            if row["cancel_requested"]:
                continue
            elif row["state"] == "approved" and row["execute_requested"] and row["execute_reserved"]:
                try:
                    self.tasks.validate_queued_execution(task_id)
                except DistributedError as exc:
                    _logger.warning("Queued execution remains blocked for %s: %s", task_id, exc.code)
                    continue
                self._schedule(task_id, "execute")
            elif row["state"] not in {"approved", "awaiting_approval"} and row["prepare_requested"]:
                self._schedule(task_id, "prepare")

    async def _recovery_loop(self) -> None:
        while True:
            await asyncio.sleep(min(10.0, self.tasks.owner_ttl_seconds / 2))
            try:
                self._recover()
            except Exception:
                _logger.exception("Production task recovery sweep failed")

    def _schedule(self, task_id: str, command: str) -> None:
        cancellation = threading.Event()
        task = asyncio.create_task(self._run(task_id, command, cancellation))
        self.running[task_id] = _Run(command, cancellation, task)

    def authorize(self, project_id: str, task_id: str, principal_token_hash: str) -> None:
        with self.tasks.database.connect() as connection:
            _owned_task(connection, project_id, task_id, principal_token_hash)

    def start(
        self, project_id: str, task_id: str, principal_token_hash: str, command: str, key: str,
    ) -> bool:
        self.authorize(project_id, task_id, principal_token_hash)
        if command not in {"prepare", "execute"}:
            raise DistributedError("task_request_invalid", "Task command is invalid.", 422)
        running = self.running.get(task_id)
        if running is not None and running.command != command:
            raise DistributedError("task_owner_conflict", "Another task command is still running.", 409)
        new = self.tasks.request_command(task_id, principal_token_hash, command, key)
        if new:
            self._schedule(task_id, command)
        return new

    def reserve_execution(
        self, project_id: str, task_id: str, principal_token_hash: str, key: str, expected_state_version: int,
    ) -> bool:
        self.authorize(project_id, task_id, principal_token_hash)
        return self.tasks.request_command(
            task_id, principal_token_hash, "reserve_execution", key, expected_state_version=expected_state_version,
        )

    def cancel(self, project_id: str, task_id: str, principal_token_hash: str, key: str) -> bool:
        self.authorize(project_id, task_id, principal_token_hash)
        new = self.tasks.request_command(task_id, principal_token_hash, "cancel", key)
        running = self.running.get(task_id)
        if running is not None:
            running.cancellation.set()
        else:
            row = self.tasks.task(task_id)
            if row["state"] not in TERMINAL_STATES and row["state"] not in PRE_ADMISSION_STATES:
                self.tasks.revoke_task(task_id, "task_cancelled")
        return new

    async def _run(self, task_id: str, command: str, cancellation: threading.Event) -> None:
        try:
            async with self.run_lock:
                if self.tasks.task(task_id)["state"] in TERMINAL_STATES:
                    return
                if command == "prepare":
                    await self.runner.prepare(task_id, cancellation=cancellation)
                else:
                    await self.runner.execute(task_id, cancellation=cancellation)
        except asyncio.CancelledError:
            raise
        except QueuedExecutionBlocked as exc:
            _logger.warning("Queued execution remains blocked for %s: %s", task_id, exc.code)
        except Exception:
            _logger.exception("Production task worker failed unexpectedly")
            try:
                self.tasks.recover_after_restart()
                if self.tasks.task(task_id)["state"] in PRE_ADMISSION_STATES:
                    owner = self.tasks.acquire_owner(task_id, self.runner.owner_id)
                    try:
                        self.tasks.fail_before_admission(
                            owner, "failed", "task_worker_failed", "Task worker failed unexpectedly.",
                        )
                    finally:
                        self.tasks.release_owner(owner)
            except DistributedError:
                _logger.warning("Production task worker failure requires recovery", exc_info=True)
        finally:
            self.running.pop(task_id, None)

    async def close(self) -> None:
        if self.recovery_task is not None:
            self.recovery_task.cancel()
            await asyncio.gather(self.recovery_task, return_exceptions=True)
            self.recovery_task = None
        runs = list(self.running.values())
        for run in runs:
            run.cancellation.set()
            run.task.cancel()
        if runs:
            await asyncio.gather(*(run.task for run in runs), return_exceptions=True)
        close_worker = getattr(self.runner.worker, "close", None)
        if callable(close_worker):
            await run_worker_call(close_worker, None)


def production_task_controller() -> ProductionTaskController | None:
    """Ordinary production initialization has no qualified task controller."""
    return None

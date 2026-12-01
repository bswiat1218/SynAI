from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import os
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from synai.broker import filesystem as filesystem_module
from synai.broker.app import BrokerService, ReconciliationPayload, create_app
from synai.broker.config import BrokerReadiness
from synai.broker.protocol import BrokerError, TaskClaim, sign_claim
from synai.broker.reconciliation import (
    ReconciliationRequest,
    proves_release,
    seal_evidence,
    sign_reconciliation_request,
    validate_evidence_shape,
)
from synai.broker.registry import BrokerRegistry, RegistryTrust
from synai.broker.quota_slots import QuotaSlotManager
from synai.broker.runtime import RootlessPodmanRuntime
from synai.web.task_reconciliation import TaskReconciliationService
from tests.test_broker import CLAIM_PRIVATE, HASH, FakeQuotaManager, claim, config


TASK = "1" * 32
ALLOCATION = "a" * 32
CONTAINER = "c" * 64
UNRELATED_CONTAINER = "e" * 64
BROKER_IDENTITY = "d" * 64
SIGNER = Ed25519PrivateKey.from_private_bytes(CLAIM_PRIVATE)


async def _valid_lease(*_: object) -> bool:
    return True


def reconciliation_request(
    *, mode: str = "remove", generation: int = 2, task_id: str = TASK, allocation_id: str = ALLOCATION,
    snapshot_digest: str = HASH, now: int | None = None, request_id: str | None = None,
) -> ReconciliationRequest:
    current = int(time.time()) if now is None else now
    return ReconciliationRequest(
        schema_version=1,
        request_id=request_id or os.urandom(16).hex(),
        task_id=task_id,
        allocation_id=allocation_id,
        mode=mode,
        lease_generation=generation,
        snapshot_digest=snapshot_digest,
        image_digest="a" * 64,
        resource_profile="python-small",
        issuer="synai-core:" + "9" * 32,
        audience=f"synai-broker-reconcile:{allocation_id}",
        issued_at=current,
        deadline=current + 60,
    )


def payload(request: ReconciliationRequest, signer: Ed25519PrivateKey = SIGNER) -> ReconciliationPayload:
    return ReconciliationPayload(
        schema_version=1, request=request.to_dict(),
        signature=sign_reconciliation_request(request, signer),
    )


class BrokerReconciliationDeadlineIsolationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE broker_tasks (
                task_id TEXT PRIMARY KEY, allocation_id TEXT, snapshot_digest TEXT, image_digest TEXT,
                profile TEXT, lease_generation INTEGER, fencing_token_hash TEXT, state TEXT,
                updated_at INTEGER, slot_id TEXT, slot_owner_token_hash TEXT
            );
            CREATE TABLE broker_slots (
                slot_id TEXT PRIMARY KEY, state TEXT, task_id TEXT, allocation_id TEXT,
                owner_token_hash TEXT, release_evidence TEXT, updated_at INTEGER
            );
            CREATE TABLE broker_containers (
                task_id TEXT PRIMARY KEY, allocation_id TEXT, image_digest TEXT, snapshot_digest TEXT,
                resource_profile TEXT, container_id TEXT, lifecycle_state TEXT, cleanup_evidence TEXT,
                reconciliation_evidence TEXT
            );
            CREATE TABLE broker_operations (
                task_id TEXT, operation_id TEXT, claim_id TEXT, kind TEXT, state TEXT,
                created_at INTEGER, updated_at INTEGER
            );
            CREATE TABLE broker_reconciliation_requests (
                request_id TEXT PRIMARY KEY, task_id TEXT, allocation_id TEXT, mode TEXT,
                lease_generation INTEGER, request_digest TEXT, evidence_json TEXT, created_at INTEGER
            );
        """)
        self.request = reconciliation_request(now=1_000_000)
        self.clock = [self.request.issued_at]
        self.db.execute(
            "INSERT INTO broker_tasks VALUES (?, ?, ?, ?, ?, 1, ?, 'ready', 0, 'slot', ?)",
            (TASK, ALLOCATION, HASH, self.request.image_digest, self.request.resource_profile, "b" * 64, "c" * 64),
        )
        self.db.execute(
            "INSERT INTO broker_slots VALUES ('slot', 'allocated', ?, ?, ?, NULL, 0)",
            (TASK, ALLOCATION, "c" * 64),
        )
        self.registry = object.__new__(BrokerRegistry)
        self.registry.failure_code = None
        self.registry.trust = RegistryTrust.COMPLETE
        self.registry.config = SimpleNamespace(claim_key=SIGNER.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        ))

        @contextlib.contextmanager
        def connect():
            yield self.db

        self.registry.connect = connect

    def test_request_expiring_while_acquiring_registry_lock_is_refused(self) -> None:
        self.db.set_trace_callback(
            lambda sql: self.clock.__setitem__(0, self.request.deadline) if sql == "BEGIN IMMEDIATE" else None,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            with self.assertRaises(BrokerError) as expired:
                self.registry.begin_reconciliation(
                    self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
                )
        self.assertEqual(expired.exception.code, "reconciliation_request_expired")
        self.assertEqual(self.db.execute("SELECT count(*) FROM broker_reconciliation_requests").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    async def test_cleanup_crossing_deadline_cannot_release_broker_slot(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            service = object.__new__(BrokerService)
            service.registry = self.registry
            service._clean_reconciled_root = Mock(
                side_effect=lambda _request, _view: self.clock.__setitem__(0, self.request.deadline),
            )
            service._reconciliation_evidence = Mock(side_effect=lambda _request, _view, **kwargs: kwargs)
            result = await service._remove_allocation(self.request, view)
        self.assertEqual(result["error"], "reconciliation_request_expired")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "uncertain")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_release_requires_the_exact_unexpired_signed_request(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            altered = dataclasses.replace(self.request, deadline=self.request.deadline + 1)
            with self.assertRaises(BrokerError) as fenced:
                self.registry.finish_reconciliation(altered, "x" * 64)
            self.assertEqual(fenced.exception.code, "reconciliation_fenced")
            self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
            self.registry.finish_reconciliation(self.request, "x" * 64)
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "free")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "removed")

    def test_release_rechecks_deadline_after_acquiring_registry_lock(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            self.db.set_trace_callback(
                lambda sql: self.clock.__setitem__(0, self.request.deadline) if sql == "BEGIN IMMEDIATE" else None,
            )
            with self.assertRaises(BrokerError) as expired:
                self.registry.finish_reconciliation(self.request, "x" * 64)
        self.assertEqual(expired.exception.code, "reconciliation_request_expired")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_reconciliation_admission_rechecks_deadline_before_commit(self) -> None:
        self.db.set_trace_callback(
            lambda sql: self.clock.__setitem__(0, self.request.deadline)
            if sql.startswith("UPDATE broker_slots SET state = 'quarantined'") else None,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            with self.assertRaises(BrokerError) as expired:
                self.registry.begin_reconciliation(
                    self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
                )
        self.assertEqual(expired.exception.code, "reconciliation_request_expired")
        self.assertEqual(self.db.execute("SELECT count(*) FROM broker_reconciliation_requests").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    def test_reconciliation_release_rechecks_deadline_before_commit(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            self.db.set_trace_callback(
                lambda sql: self.clock.__setitem__(0, self.request.deadline)
                if sql.startswith("UPDATE broker_slots SET state = 'free'") else None,
            )
            with self.assertRaises(BrokerError) as expired:
                self.registry.finish_reconciliation(self.request, "x" * 64)
        self.assertEqual(expired.exception.code, "reconciliation_request_expired")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "cleaning_up")

    async def test_removal_rechecks_deadline_before_each_runtime_mutation(self) -> None:
        for boundary, expected in (("stop", []), ("kill", ["stop"]), ("rm", []), ("current", ["stop", "rm"])):
            with self.subTest(boundary=boundary):
                self.clock[0] = self.request.issued_at
                runtime = object.__new__(RootlessPodmanRuntime)
                runtime._containment_locks = {}
                runtime.emergency_containment_available = Mock(return_value=True)
                runtime.reconciliation_runtime_trusted = Mock(return_value=True)
                runtime._validate_containment_record = Mock()
                record = {"container_id": CONTAINER, "allocation_id": ALLOCATION}
                registry = Mock()
                record_reads = [0]

                def container_record(_task):
                    record_reads[0] += 1
                    if boundary == "rm" and record_reads[0] == 2:
                        self.clock[0] = self.request.deadline
                    return record

                registry.container_record.side_effect = container_record
                runtime.registry = registry
                inspections = [0]

                async def inspect(_task, _record):
                    inspections[0] += 1
                    if boundary == "stop" and inspections[0] == 1:
                        self.clock[0] = self.request.deadline
                    running = boundary != "rm" and (inspections[0] == 1 or boundary == "kill")
                    return {"State": {"Running": running}}

                async def invoke(*args, **_kwargs):
                    if boundary == "kill" and args[0] == "stop":
                        self.clock[0] = self.request.deadline
                    return ""

                runtime._containment_inspect = AsyncMock(side_effect=inspect)
                runtime._run = AsyncMock(side_effect=invoke)
                runtime._container_exists = AsyncMock(return_value=False)
                service = object.__new__(BrokerService)
                service.registry = Mock()
                service.runtime = runtime
                view = {"task": {"task_id": TASK}, "container": {
                    "container_id": CONTAINER, "lifecycle_state": "owned",
                }, "operations": []}
                service.registry.reconciliation_view.return_value = view
                service._clean_reconciled_root = Mock()
                service._reconciliation_evidence = Mock(side_effect=lambda _request, _view, **kwargs: kwargs)
                with patch("synai.broker.runtime.time.time", side_effect=lambda: self.clock[0]):
                    result = await service._remove_allocation(self.request, view)
                self.assertEqual([call.args[0] for call in runtime._run.await_args_list], expected)
                if boundary != "current":
                    self.assertEqual(result["error"], "reconciliation_request_expired")
                    service._clean_reconciled_root.assert_not_called()
                    service.registry.abandon_reconciliation.assert_called_once_with(TASK, ALLOCATION)
                else:
                    self.assertEqual((result["observed"], result["outcome"]), ("verified_absent", "removed"))

    async def test_reconciliation_stops_workspace_cleanup_when_request_expires(self) -> None:
        deleted: list[str] = []

        def clean(_task, *, allow_quarantined=False, before_remove=None):
            self.assertTrue(allow_quarantined)
            for name in ("first", "second"):
                if before_remove is not None:
                    before_remove()
                deleted.append(name)
                self.clock[0] = self.request.deadline

        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            service = object.__new__(BrokerService)
            service.registry = self.registry
            service.quota_manager = SimpleNamespace(
                clean_task_root=clean, remove_empty_task_root=Mock(),
                inspector=SimpleNamespace(inspect=Mock()),
            )
            service._reconciliation_evidence = Mock(side_effect=lambda _request, _view, **kwargs: kwargs)
            result = await service._remove_allocation(self.request, view)
        self.assertEqual(deleted, ["first"])
        self.assertEqual(result["error"], "reconciliation_request_expired")
        service.quota_manager.remove_empty_task_root.assert_not_called()
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_workspace_removal_checks_authority_before_each_unlink(self) -> None:
        root = Mock()
        root.fd, root.owner_uid = 10, 1000
        root.open.return_value = 11
        info = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=1000, st_dev=2, st_ino=3)
        expired = [False]

        def guard():
            if expired[0]:
                raise BrokerError("reconciliation_request_expired", "expired", 403)

        def unlink(_name, *, dir_fd):
            self.assertEqual(dir_fd, root.fd)
            expired[0] = True

        fake_os = SimpleNamespace(
            listdir=Mock(return_value=["first", "second"]), stat=Mock(return_value=info),
            unlink=Mock(side_effect=unlink), close=Mock(), fsync=Mock(),
            O_RDONLY=os.O_RDONLY, O_NONBLOCK=os.O_NONBLOCK,
        )
        with patch.object(filesystem_module, "os", fake_os), \
                patch.object(filesystem_module, "walk_files", return_value=()), \
                patch.object(filesystem_module, "mount_identity", return_value=(2, 3, 0)):
            with self.assertRaises(BrokerError) as refused:
                filesystem_module.remove_tree(root, before_remove=guard)
        self.assertEqual(refused.exception.code, "reconciliation_request_expired")
        fake_os.unlink.assert_called_once_with("first", dir_fd=root.fd)
        root.forget_file.assert_called_once_with("first")

    async def test_other_instance_cannot_release_an_uncertain_prepare_with_live_worker(self) -> None:
        self.db.execute(
            "INSERT INTO broker_operations VALUES (?, ?, ?, 'prepare', 'uncertain', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        entered, release = asyncio.Event(), asyncio.Event()
        first_instance_lock = asyncio.Lock()

        async def physical_worker():
            async with first_instance_lock:
                entered.set()
                await release.wait()

        worker = asyncio.create_task(physical_worker())
        await entered.wait()
        second = object.__new__(BrokerService)
        second.registry = self.registry
        second.config = self.registry.config
        second._closed = False
        second._started = True
        second.broker_identity = BROKER_IDENTITY
        second._containment_tasks = {}
        second._task_locks = {}
        second._clean_reconciled_root = Mock()
        try:
            with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                response = await second.reconcile(payload(self.request))
            evidence = response["evidence"]
            self.assertFalse(proves_release(evidence))
            self.assertEqual(evidence["error_code"], "worker_custody_unresolved")
            second._clean_reconciled_root.assert_not_called()
            self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
            self.assertFalse(worker.done())
        finally:
            release.set()
            await worker

    async def test_inspection_is_inconclusive_while_worker_custody_is_uncertain(self) -> None:
        self.db.execute(
            "INSERT INTO broker_operations VALUES (?, ?, ?, 'prepare', 'uncertain', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service.config = self.registry.config
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service._containment_tasks = {}
        service._task_locks = {}
        service.runtime = Mock()
        request = reconciliation_request(mode="inspect", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            response = await service.reconcile(payload(request))
        evidence = response["evidence"]
        self.assertEqual(evidence["observed_state"], "inspection_inconclusive")
        self.assertEqual(evidence["error_code"], "worker_custody_unresolved")
        self.assertFalse(evidence["ownership_verified"])
        self.assertEqual(service.runtime.mock_calls, [])
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    def test_registry_does_not_release_while_operation_custody_is_uncertain(self) -> None:
        self.db.execute(
            "INSERT INTO broker_operations VALUES (?, ?, ?, 'prepare', 'uncertain', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            with self.assertRaises(BrokerError) as refused:
                self.registry.finish_reconciliation(self.request, "fabricated-proof")
        self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_free_slot_is_not_release_proof_for_an_unfinished_task(self) -> None:
        self.db.execute(
            "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, owner_token_hash = NULL",
        )
        for mode in ("inspect", "remove"):
            request = reconciliation_request(mode=mode, now=self.clock[0])
            with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                view = self.registry.begin_reconciliation(
                    request.to_dict(), sign_reconciliation_request(request, SIGNER), request.issued_at,
                )
            self.assertEqual(view["binding"], "custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "ready")

    def test_reconciliation_cannot_finish_if_slot_release_updates_no_row(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            self.db.execute(
                "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, owner_token_hash = NULL",
            )
            with self.assertRaises(BrokerError):
                self.registry.finish_reconciliation(self.request, "fabricated-proof")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "cleaning_up")

    async def test_completion_requires_current_custody_after_runtime_termination(self) -> None:
        selected = claim("complete", {})
        self.db.execute("UPDATE broker_tasks SET state = 'running'")
        self.db.execute(
            "INSERT INTO broker_operations VALUES (?, ?, ?, 'complete', 'running', 0, 0)",
            (TASK, selected.operation_id, selected.claim_id),
        )
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service._require_operation_lease = AsyncMock()

        async def terminate(_task, *, authorize):
            await authorize()
            self.db.execute("UPDATE broker_operations SET state = 'uncertain'")
            return "stopped"

        service.runtime = SimpleNamespace(terminate_owned=terminate)
        with self.assertRaises(BrokerError) as refused:
            await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "running")

        self.db.execute("UPDATE broker_operations SET state = 'running'")
        service.runtime = SimpleNamespace(terminate_owned=AsyncMock(return_value="stopped"))
        result = await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "completed")

    async def test_normal_cleanup_checks_registry_custody_before_each_file_removal(self) -> None:
        selected = claim("cancel", {})
        self.db.execute("ALTER TABLE broker_tasks ADD COLUMN project_id TEXT")
        self.db.execute("ALTER TABLE broker_tasks ADD COLUMN snapshot_id TEXT")
        self.db.execute(
            "INSERT INTO broker_operations VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
            (TASK, selected.operation_id, selected.claim_id),
        )
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service._require_operation_lease = AsyncMock()
        deleted: list[str] = []

        def clean(_task, *, before_remove):
            for name in ("first", "second"):
                before_remove()
                deleted.append(name)
                self.db.execute("UPDATE broker_operations SET state = 'uncertain'")

        service.quota_manager = SimpleNamespace(clean_task_root=clean)
        with self.assertRaises(BrokerError) as refused:
            await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        self.assertEqual(deleted, ["first"])
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks").fetchone()[0], "uncertain")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    async def test_inconclusive_inspection_retains_custody_after_unreaped_runtime_child(self) -> None:
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute(
            "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, owner_token_hash = NULL",
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service._containment_tasks = {}
        service._task_locks = {}
        service.runtime = SimpleNamespace(
            reconciliation_runtime_trusted=Mock(return_value=True),
            _container_exists=AsyncMock(side_effect=BrokerError(
                "runtime_process_lifetime_unresolved", "Child termination is unproven.", 503,
            )),
        )
        request = reconciliation_request(mode="inspect", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            response = await service.reconcile(payload(request))
            following = reconciliation_request(mode="inspect", generation=3, now=self.clock[0])
            view = self.registry.begin_reconciliation(
                following.to_dict(), sign_reconciliation_request(following, SIGNER), following.issued_at,
            )
        self.assertEqual(response["evidence"]["observed_state"], "runtime_unavailable")
        self.assertIsNone(self.db.execute(
            "SELECT evidence_json FROM broker_reconciliation_requests WHERE request_id = ?",
            (request.request_id,),
        ).fetchone()[0])
        self.assertEqual(view["binding"], "custody_unresolved")

    async def test_removed_container_recovery_requires_exact_identity_and_runtime_trust(self) -> None:
        record = {
            "task_id": TASK, "allocation_id": ALLOCATION, "task_allocation_id": ALLOCATION,
            "container_id": CONTAINER, "image_digest": self.request.image_digest,
            "task_image_digest": self.request.image_digest, "snapshot_digest": HASH,
            "task_snapshot_digest": HASH, "resource_profile": self.request.resource_profile,
            "task_profile": self.request.resource_profile, "lifecycle_state": "removed",
        }
        for container_id, trust in (
            ("c" * 32, [True]), (CONTAINER, [False]), (CONTAINER, [True, False]),
        ):
            with self.subTest(container_id=container_id, trust=trust):
                runtime = object.__new__(RootlessPodmanRuntime)
                runtime.config = SimpleNamespace(
                    image_digest="sha256:" + self.request.image_digest,
                    profile=SimpleNamespace(name=self.request.resource_profile),
                )
                runtime.registry = Mock()
                runtime.registry.container_record.return_value = {**record, "container_id": container_id}
                runtime.reconciliation_runtime_trusted = Mock(side_effect=trust)
                runtime._container_exists = AsyncMock(return_value=False)
                with self.assertRaises(BrokerError):
                    await runtime.verify_removed(TASK)
                runtime.registry.record_reconciliation.assert_not_called()
        runtime = object.__new__(RootlessPodmanRuntime)
        runtime.config = SimpleNamespace(
            image_digest="sha256:" + self.request.image_digest,
            profile=SimpleNamespace(name=self.request.resource_profile),
        )
        runtime.registry = Mock()
        runtime.registry.container_record.return_value = record
        runtime.reconciliation_runtime_trusted = Mock(return_value=True)
        runtime._container_exists = AsyncMock(return_value=False)
        await runtime.verify_removed(TASK)
        runtime._container_exists.assert_awaited_once_with(CONTAINER)
        runtime.registry.record_reconciliation.assert_called_once()

    async def test_release_settlement_does_not_repeat_inspection_trust_check(self) -> None:
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = Mock()
        service.registry.begin_reconciliation.return_value = {
            "binding": "ok", "container": {"container_id": CONTAINER},
        }
        service._containment_tasks = {}
        service._task_locks = {}
        service.runtime = SimpleNamespace(
            reconciliation_runtime_trusted=Mock(side_effect=AssertionError("unexpected inspection")),
        )
        service._remove_allocation = AsyncMock(return_value={"result": "released"})
        with patch("synai.broker.app.time.time", return_value=self.clock[0]), \
             patch("synai.broker.app.seal_evidence", return_value={"result": "released"}), \
             patch("synai.broker.app.proves_release", return_value=True):
            await service.reconcile(payload(self.request))
        service.registry.store_reconciliation_evidence.assert_called_once()

    async def test_reconciliation_stops_runtime_mutation_after_slot_custody_is_revoked(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        old_task = "9" * 32
        self.db.execute(
            "INSERT INTO broker_tasks(task_id, allocation_id, snapshot_digest, image_digest, profile, "
            "lease_generation, fencing_token_hash, state, updated_at, slot_id, slot_owner_token_hash) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, 'removed', 0, 'slot', ?)",
            (old_task, "8" * 32, HASH, self.request.image_digest, self.request.resource_profile, "b" * 64, "d" * 64),
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'owned', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (old_task, "8" * 32, self.request.image_digest, HASH, self.request.resource_profile, "e" * 64),
        )
        entered, release = asyncio.Event(), asyncio.Event()
        inspections = 0

        async def inspect(_task, _record):
            nonlocal inspections
            inspections += 1
            if inspections == 1:
                entered.set()
                await release.wait()
                return {"State": {"Running": True}}
            return {"State": {"Running": False}}

        runtime = object.__new__(RootlessPodmanRuntime)
        runtime.registry = self.registry
        runtime._containment_locks = {}
        runtime.emergency_containment_available = Mock(return_value=True)
        runtime.reconciliation_runtime_trusted = Mock(return_value=True)
        runtime._validate_containment_record = Mock()
        runtime._containment_inspect = AsyncMock(side_effect=inspect)
        runtime._run = AsyncMock(return_value="")
        runtime._container_exists = AsyncMock(return_value=False)
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service.runtime = runtime
        service._containment_tasks = {}
        service._task_locks = {}
        service._clean_reconciled_root = Mock()
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            worker = asyncio.create_task(service.reconcile(payload(self.request)))
            await entered.wait()
            try:
                with self.assertRaises(BrokerError):
                    self.registry.begin_containment(old_task, allow_removed=True)
            finally:
                release.set()
                response = await worker
        runtime._run.assert_not_awaited()
        service._clean_reconciled_root.assert_not_called()
        self.assertFalse(proves_release(response["evidence"]))
        self.assertEqual(self.db.execute("SELECT state FROM broker_tasks WHERE task_id = ?", (TASK,)).fetchone()[0], "uncertain")

    async def test_reconciliation_stops_workspace_deletion_after_custody_is_revoked(self) -> None:
        deleted: list[str] = []

        def clean(_task, *, allow_quarantined=False, before_remove=None):
            for name in ("first", "second"):
                before_remove()
                deleted.append(name)
                self.db.execute("UPDATE broker_tasks SET state = 'uncertain' WHERE task_id = ?", (TASK,))

        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            service = object.__new__(BrokerService)
            service.registry = self.registry
            service.quota_manager = SimpleNamespace(
                clean_task_root=clean, remove_empty_task_root=Mock(), inspector=SimpleNamespace(inspect=Mock()),
            )
            service._reconciliation_evidence = Mock(side_effect=lambda _request, _view, **kwargs: kwargs)
            response = await service._remove_allocation(self.request, view)
        self.assertEqual(deleted, ["first"])
        self.assertNotEqual(response["observed"], "verified_absent")
        service.quota_manager.remove_empty_task_root.assert_not_called()

    async def test_pending_removal_cannot_be_superseded_by_another_instance(self) -> None:
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            service = object.__new__(BrokerService)
            service._closed = False
            service._started = True
            service.broker_identity = BROKER_IDENTITY
            service.config = self.registry.config
            service.registry = self.registry
            service._containment_tasks = {}
            service._task_locks = {}
            for mode in ("inspect", "remove"):
                with self.subTest(mode=mode):
                    other = reconciliation_request(mode=mode, generation=3, now=self.clock[0])
                    with self.assertRaises(BrokerError) as refused:
                        await service.reconcile(payload(other))
                    self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
                    with self.assertRaises(BrokerError) as replay:
                        self.registry.begin_reconciliation(
                            other.to_dict(), sign_reconciliation_request(other, SIGNER), other.issued_at,
                        )
                    self.assertEqual(replay.exception.code, "request_replayed")
            self.assertEqual(self.db.execute("SELECT lease_generation FROM broker_tasks").fetchone()[0], 2)
            self.registry.store_reconciliation_evidence(self.request.request_id, "{}")
            following = reconciliation_request(mode="inspect", generation=3, now=self.clock[0])
            self.registry.begin_reconciliation(
                following.to_dict(), sign_reconciliation_request(following, SIGNER), following.issued_at,
            )

    def test_pending_inspection_cannot_be_superseded_by_removal(self) -> None:
        inspection = reconciliation_request(mode="inspect", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            first = self.registry.begin_reconciliation(
                inspection.to_dict(), sign_reconciliation_request(inspection, SIGNER), inspection.issued_at,
            )
            removal = reconciliation_request(mode="remove", generation=3, now=self.clock[0])
            following = self.registry.begin_reconciliation(
                removal.to_dict(), sign_reconciliation_request(removal, SIGNER), removal.issued_at,
            )
        self.assertEqual(first["binding"], "ok")
        self.assertEqual(following["binding"], "custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    async def test_inconclusive_removal_retains_durable_custody_across_requests(self) -> None:
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service._containment_tasks = {}
        service._task_locks = {}

        async def unconfirmed(request, view):
            return service._reconciliation_evidence(
                request, view, observed="runtime_unavailable", outcome="failed",
                ownership=False, container_id=None, error="worker_custody_unresolved",
            )

        service._remove_allocation = unconfirmed
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            evidence = (await service.reconcile(payload(self.request)))["evidence"]
            self.assertEqual(evidence["observed_state"], "runtime_unavailable")
            self.assertIsNone(self.db.execute("SELECT evidence_json FROM broker_reconciliation_requests").fetchone()[0])
            following = reconciliation_request(mode="inspect", generation=3, now=self.clock[0])
            with self.assertRaises(BrokerError) as refused:
                await service.reconcile(payload(following))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_normal_release_cannot_bypass_pending_reconciliation_custody(self) -> None:
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            self.db.execute("UPDATE broker_tasks SET state = 'removed'")
            self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
            self.db.execute(
                "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
                "VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
                (TASK, "2" * 32, "3" * 32),
            )
            with self.assertRaises(BrokerError):
                self.registry.release_slot(
                    TASK, "proof", operation_id="2" * 32, result_json="{}", deadline=self.request.deadline,
                )
        self.assertNotEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "free")

    def test_normal_release_atomically_completes_its_own_running_operation(self) -> None:
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        self.registry.release_slot(
            TASK, "proof", operation_id="2" * 32, result_json="{}", deadline=int(time.time()) + 60,
        )
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "free")
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "completed")

    async def test_normal_release_refuses_expiry_while_waiting_for_registry_lock(self) -> None:
        selected = claim("cancel", {})
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
            (TASK, selected.operation_id, selected.claim_id),
        )
        self.registry.task_slot = Mock(return_value={"slot_id": "slot", "release_evidence": "proof"})
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service.config = SimpleNamespace(quota_slots=[SimpleNamespace(slot_id="slot")])
        service.quota_manager = SimpleNamespace(
            remove_empty_task_root=Mock(), inspector=SimpleNamespace(inspect=Mock()),
        )
        service.lease_validator = AsyncMock(return_value=True)
        clock = [selected.issued_at]
        self.db.set_trace_callback(
            lambda sql: clock.__setitem__(0, selected.deadline) if sql == "BEGIN IMMEDIATE" else None,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: clock[0]):
            with self.assertRaises(BrokerError) as expired:
                await service.release_task_slot(selected, "signature", "{}")
        self.assertEqual(expired.exception.code, "claim_invalid")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "release_pending")
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "running")

    async def test_normal_release_uses_real_lease_validation(self) -> None:
        selected = claim("cancel", {})
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
            (TASK, selected.operation_id, selected.claim_id),
        )
        self.registry.task_slot = Mock(return_value={"slot_id": "slot", "release_evidence": "proof"})
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service.config = SimpleNamespace(quota_slots=[SimpleNamespace(slot_id="slot")])
        service.quota_manager = SimpleNamespace(
            remove_empty_task_root=Mock(), inspector=SimpleNamespace(inspect=Mock()),
        )
        service.lease_validator = AsyncMock(return_value=True)
        await service.release_task_slot(selected, "signature", "{}")
        self.assertEqual(service.lease_validator.await_count, 2)
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "free")
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "completed")

    def test_normal_release_rolls_back_if_claim_expires_before_commit(self) -> None:
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'cancel', 'running', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        self.db.set_trace_callback(
            lambda sql: self.clock.__setitem__(0, self.request.deadline)
            if sql.startswith("UPDATE broker_slots SET state = 'free'") else None,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            with self.assertRaises(BrokerError) as expired:
                self.registry.release_slot(
                    TASK, "proof", operation_id="2" * 32, result_json="{}", deadline=self.request.deadline,
                )
        self.assertEqual(expired.exception.code, "claim_invalid")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "release_pending")
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "running")

    def test_restart_never_replays_pending_physical_slot_release(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        manager = object.__new__(QuotaSlotManager)
        manager.registry = self.registry
        self.registry.container_record = Mock(return_value=None)
        manager._require_file_authority = Mock()
        manager.remove_empty_task_root = Mock()
        manager.verify_startup = Mock()
        manager.recover_pending_releases()
        manager.remove_empty_task_root.assert_not_called()
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_legacy_pending_release_stays_unreleasable_after_quarantine(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
        manager = object.__new__(QuotaSlotManager)
        manager.registry = self.registry
        manager._require_file_authority = Mock()
        manager.verify_startup = Mock()
        manager.recover_pending_releases()
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
            self.assertTrue(any(item["state"] == "uncertain" for item in view["operations"]))
            with self.assertRaises(BrokerError):
                self.registry.finish_reconciliation(self.request, "fabricated-proof")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    def test_every_pending_release_quarantine_path_records_uncertain_custody(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        paths = {
            "slot": lambda: self.registry.quarantine_slot(TASK),
            "storage_loss": lambda: self.registry.quarantine_all_for_storage_loss("test"),
            "preparation": lambda: self.registry.finish_incomplete_preparation(TASK, "uncertain"),
            "reconciliation": lambda: self.registry.abandon_reconciliation(TASK, ALLOCATION),
        }
        for name, quarantine in paths.items():
            with self.subTest(path=name):
                self.db.execute("DELETE FROM broker_operations")
                self.db.execute("UPDATE broker_tasks SET state = 'ready'")
                self.db.execute("UPDATE broker_slots SET state = 'release_pending'")
                quarantine()
                self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
                self.assertEqual(
                    self.db.execute("SELECT kind, state FROM broker_operations").fetchone()[:],
                    ("release_recovery", "uncertain"),
                )

    def test_pending_release_quarantine_and_custody_are_atomic(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        self.db.execute("UPDATE broker_slots SET state = 'release_pending'")
        self.db.execute("""
            CREATE TRIGGER reject_quarantine BEFORE UPDATE ON broker_slots
            BEGIN SELECT RAISE(ABORT, 'injected quarantine failure'); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.registry.quarantine_slot(TASK)
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "release_pending")
        self.assertEqual(self.db.execute("SELECT count(*) FROM broker_operations").fetchone()[0], 0)

    def test_schema_recovery_fences_legacy_pending_release_before_quarantine(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        self.registry.config.quota_slots = ()
        self.registry.config.storage_roles = ()
        self.registry.path = Path("broker.sqlite3")
        self.registry.seal_path = Path("registry-identity.json")
        directory = SimpleNamespace(fd=10, open=Mock(return_value=11))
        self.registry._state_directory = Mock(return_value=directory)
        self.registry._exists = Mock(return_value=False)
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute("UPDATE broker_slots SET state = 'release_pending'")
        fake_os = SimpleNamespace(
            fstat=Mock(return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.geteuid())),
            geteuid=os.geteuid, fchmod=Mock(), close=Mock(), O_RDWR=os.O_RDWR,
        )
        with patch("synai.broker.registry.os", fake_os):
            self.registry._initialize_schema()
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
        self.assertEqual(
            self.db.execute("SELECT kind, state FROM broker_operations").fetchone()[:],
            ("release_recovery", "uncertain"),
        )

    async def test_other_instance_cannot_reconcile_while_containment_is_running(self) -> None:
        selected = claim("prepare", {})
        self._configure_claim_binding(selected)
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'owned', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        entered, release = asyncio.Event(), asyncio.Event()
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service._diagnostic_error = Mock()

        async def contain(_task):
            entered.set()
            await release.wait()
            return SimpleNamespace(verified=False, state="inspection_inconclusive", evidence=None, error_code=None)

        service.runtime = SimpleNamespace(contain_recorded=contain)
        worker = asyncio.create_task(service._contain_and_persist(TASK, durable_quarantine=True))
        await entered.wait()
        try:
            with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                view = self.registry.begin_reconciliation(
                    self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
                )
            self.assertEqual(view["binding"], "operation_active")
            self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")
            self.assertFalse(worker.done())
        finally:
            release.set()
            await worker
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "uncertain")

    async def test_cancelled_reconciliation_cannot_be_replayed_by_restart(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service._containment_tasks = {}
        service._task_locks = {}
        entered = asyncio.Event()

        async def cleanup(_request, _view):
            self.db.execute("UPDATE broker_tasks SET state = 'removed'")
            self.db.execute("UPDATE broker_slots SET state = 'release_pending', release_evidence = 'proof'")
            entered.set()
            await asyncio.Event().wait()

        service._remove_allocation = cleanup
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            worker = asyncio.create_task(service.reconcile(payload(self.request)))
            await entered.wait()
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker
            following = reconciliation_request(mode="inspect", generation=3, now=self.clock[0])
            with self.assertRaises(BrokerError) as refused:
                await service.reconcile(payload(following))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.assertIsNone(self.db.execute("SELECT evidence_json FROM broker_reconciliation_requests ORDER BY rowid").fetchone()[0])
        manager = object.__new__(QuotaSlotManager)
        manager.registry = self.registry
        manager._require_file_authority = Mock()
        manager.remove_empty_task_root = Mock()
        manager.verify_startup = Mock()
        manager.recover_pending_releases()
        manager.remove_empty_task_root.assert_not_called()
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")

    async def test_cancelled_inspection_keeps_custody_and_blocks_later_removal(self) -> None:
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        entered = asyncio.Event()

        async def exists(_container_id):
            entered.set()
            await asyncio.Event().wait()

        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service._containment_tasks = {}
        service._task_locks = {}
        service.runtime = SimpleNamespace(
            reconciliation_runtime_trusted=Mock(return_value=True), _container_exists=exists,
        )
        inspection = reconciliation_request(mode="inspect", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            worker = asyncio.create_task(service.reconcile(payload(inspection)))
            await entered.wait()
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker
            removal = reconciliation_request(mode="remove", generation=3, now=self.clock[0])
            view = self.registry.begin_reconciliation(
                removal.to_dict(), sign_reconciliation_request(removal, SIGNER), removal.issued_at,
            )
        self.assertEqual(view["binding"], "custody_unresolved")
        self.assertIsNone(self.db.execute(
            "SELECT evidence_json FROM broker_reconciliation_requests WHERE request_id = ?",
            (inspection.request_id,),
        ).fetchone()[0])
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "allocated")

    async def test_containment_custody_is_settled_only_after_verified_stop(self) -> None:
        selected = claim("prepare", {})
        self._configure_claim_binding(selected)
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'prepare', 'completed', 0, 0)",
            (TASK, selected.operation_id, selected.claim_id),
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'owned', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service._diagnostic_error = Mock()
        service.runtime = SimpleNamespace(contain_recorded=AsyncMock(return_value=SimpleNamespace(
            verified=True, state="verified_stopped", evidence="proof", error_code=None,
        )))
        outcome = await service._contain_and_persist(TASK, durable_quarantine=True)
        self.assertTrue(outcome.verified)
        self.assertEqual(self.db.execute(
            "SELECT state FROM broker_operations WHERE kind = 'containment'",
        ).fetchone()[0], "completed")
        self.assertEqual(self.db.execute("SELECT lifecycle_state FROM broker_containers").fetchone()[0], "terminated")
        service.broker_identity = BROKER_IDENTITY
        view = self.registry.reconciliation_view(TASK)
        evidence = service._reconciliation_evidence(
            self.request, view, observed="verified_absent", outcome="removed",
            ownership=True, container_id=CONTAINER, error=None,
        )
        self.assertEqual(evidence["operations"], [{
            "operation_id": selected.operation_id, "claim_id": selected.claim_id,
            "kind": "prepare", "state": "completed",
        }])
        self.assertEqual(len(view["operations"]), 2)

        with sqlite3.connect(":memory:") as core:
            core.row_factory = sqlite3.Row
            core.executescript("""
                CREATE TABLE broker_claims (claim_id TEXT, operation_id TEXT, task_id TEXT, state TEXT);
                CREATE TABLE production_task_operations
                    (operation_id TEXT, claim_id TEXT, task_id TEXT, kind TEXT, state TEXT);
                CREATE TABLE broker_claim_acknowledgements (claim_id TEXT, acknowledged_at INTEGER);
            """)
            core.execute(
                "INSERT INTO broker_claims VALUES (?, ?, ?, 'completed')",
                (selected.claim_id, selected.operation_id, TASK),
            )
            core.execute(
                "INSERT INTO production_task_operations VALUES (?, ?, ?, 'prepare', 'completed')",
                (selected.operation_id, selected.claim_id, TASK),
            )
            self.assertIsNone(TaskReconciliationService._claim_conflict(core, TASK, evidence))
            self.assertEqual(
                TaskReconciliationService._claim_conflict(core, TASK, {**evidence, "operations": []}),
                "evidence_operation_missing",
            )

    async def test_cancelled_containment_keeps_custody_uncertain(self) -> None:
        selected = claim("prepare", {})
        self._configure_claim_binding(selected)
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'owned', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        service = object.__new__(BrokerService)
        service.registry = self.registry
        service._diagnostic_error = Mock()
        entered = asyncio.Event()

        async def contain(_task):
            entered.set()
            await asyncio.Event().wait()

        service.runtime = SimpleNamespace(contain_recorded=contain)
        worker = asyncio.create_task(service._contain_and_persist(TASK, durable_quarantine=True))
        await entered.wait()
        worker.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await worker
        self.assertEqual(self.db.execute("SELECT state FROM broker_operations").fetchone()[0], "uncertain")
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                self.request.to_dict(), sign_reconciliation_request(self.request, SIGNER), self.request.issued_at,
            )
        self.assertEqual(view["operations"][0]["state"], "uncertain")

    def test_rejected_inspection_does_not_strand_later_containment(self) -> None:
        selected = claim("prepare", {})
        self._configure_claim_binding(selected)
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'owned', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        custody = self.registry.begin_containment(TASK)
        inspection = reconciliation_request(mode="inspect", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                inspection.to_dict(), sign_reconciliation_request(inspection, SIGNER), inspection.issued_at,
            )
        self.assertEqual(view["binding"], "operation_active")
        self.assertIsNotNone(self.db.execute("SELECT evidence_json FROM broker_reconciliation_requests").fetchone()[0])
        self.registry.complete_operation(custody, "completed")
        self.assertIsInstance(self.registry.begin_containment(TASK), str)

    async def test_watchdog_refuses_containment_without_durable_quarantine(self) -> None:
        service = object.__new__(BrokerService)
        service.registry = Mock()
        service.runtime = SimpleNamespace(contain_recorded=AsyncMock())
        outcome = await service._contain_and_persist(TASK, durable_quarantine=False)
        self.assertFalse(outcome.verified)
        self.assertEqual(outcome.error_code, "containment_custody_unavailable")
        service.registry.begin_containment.assert_not_called()
        service.runtime.contain_recorded.assert_not_awaited()

    async def test_recovery_refuses_runtime_actions_without_containment_custody(self) -> None:
        service = object.__new__(BrokerService)
        service.operation_outcome_recorder = None
        service.registry = Mock()
        service.registry.container_records.return_value = [{
            "task_id": TASK, "lifecycle_state": "owned", "container_id": CONTAINER,
        }]
        service.registry.begin_containment.side_effect = BrokerError(
            "worker_custody_unresolved", "Unresolved worker.", 409,
        )
        service.runtime = SimpleNamespace(
            inspect_recorded=AsyncMock(), terminate_recorded=AsyncMock(),
        )
        service._diagnostic_error = Mock()
        await service._recover()
        service.runtime.inspect_recorded.assert_not_awaited()
        service.runtime.terminate_recorded.assert_not_awaited()
        service.registry.quarantine_slot.assert_called_once_with(TASK)
        service.registry.fail.assert_called_once_with(RegistryTrust.RECOVERY_INCOMPLETE, "recovery_incomplete")

    async def test_recovery_cannot_verify_removed_container_without_custody(self) -> None:
        service = object.__new__(BrokerService)
        service.operation_outcome_recorder = None
        service.registry = Mock()
        service.registry.container_records.return_value = [{
            "task_id": TASK, "lifecycle_state": "removed", "container_id": CONTAINER,
        }]
        service.registry.begin_containment.side_effect = BrokerError(
            "worker_custody_unresolved", "Unresolved worker.", 409,
        )
        service.runtime = SimpleNamespace(verify_removed=AsyncMock())
        service._diagnostic_error = Mock()
        await service._recover()
        service.runtime.verify_removed.assert_not_awaited()
        service.registry.quarantine_slot.assert_called_once_with(TASK)
        service.registry.fail.assert_called_once_with(RegistryTrust.RECOVERY_INCOMPLETE, "recovery_incomplete")

    async def test_recovery_verifies_removed_container_under_custody(self) -> None:
        service = object.__new__(BrokerService)
        service.operation_outcome_recorder = None
        service.registry = Mock()
        service.registry.container_records.return_value = [{
            "task_id": TASK, "lifecycle_state": "removed", "container_id": CONTAINER,
        }]
        service.registry.begin_containment.return_value = "b" * 32
        service.runtime = SimpleNamespace(verify_removed=AsyncMock())
        service._diagnostic_error = Mock()
        await service._recover()
        service.registry.begin_containment.assert_called_once_with(TASK, allow_removed=True)
        service.runtime.verify_removed.assert_awaited_once_with(TASK)
        service.registry.complete_operation.assert_called_once_with("b" * 32, "completed")

    def test_removed_container_inspection_reserves_custody_after_slot_release(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute(
            "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, owner_token_hash = NULL",
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        self.assertIsInstance(self.registry.begin_containment(TASK, allow_removed=True), str)

    async def test_free_slot_cannot_be_allocated_during_old_container_verification(self) -> None:
        selected = claim("prepare", {}, now=self.clock[0])
        self._configure_claim_binding(selected)
        self.db.execute("ALTER TABLE broker_tasks ADD COLUMN created_at INTEGER")
        for column, definition in (
            ("path", "TEXT"), ("filesystem_uuid", "TEXT"), ("project_id", "INTEGER"),
            ("byte_limit", "INTEGER"), ("inode_limit", "INTEGER"),
        ):
            self.db.execute(f"ALTER TABLE broker_slots ADD COLUMN {column} {definition}")
        self.registry.config.quota_slots = [SimpleNamespace(
            slot_id="slot", path="fixture", filesystem_uuid="fs", project_id=1,
            byte_limit=100, inode_limit=10,
        )]
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute(
            "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, owner_token_hash = NULL, "
            "path = 'fixture', filesystem_uuid = 'fs', project_id = 1, byte_limit = 100, inode_limit = 10",
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        custody = self.registry.begin_containment(TASK, allow_removed=True)
        following = dataclasses.replace(
            selected, task_id="9" * 32, allocation_id="8" * 32, audience="synai-broker:" + "8" * 32,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            with self.assertRaises(BrokerError) as refused:
                self.registry.authorize(following, sign_claim(following, CLAIM_PRIVATE))
        self.assertEqual(refused.exception.code, "quota_slot_pool_exhausted")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "free")
        self.db.execute("ALTER TABLE broker_operations ADD COLUMN result_json TEXT")
        self.registry.complete_operation(custody, "completed")
        entered, release = asyncio.Event(), asyncio.Event()

        async def exists(_container_id):
            entered.set()
            await release.wait()
            return False

        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        service.config = self.registry.config
        service.registry = self.registry
        service._containment_tasks = {}
        service._task_locks = {}
        service.runtime = SimpleNamespace(
            reconciliation_runtime_trusted=Mock(return_value=True), _container_exists=exists,
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            inspection = reconciliation_request(mode="inspect", now=self.clock[0])
            worker = asyncio.create_task(service.reconcile(payload(inspection)))
            await entered.wait()
            try:
                with self.assertRaises(BrokerError) as pending:
                    self.registry.authorize(following, sign_claim(following, CLAIM_PRIVATE))
                self.assertEqual(pending.exception.code, "quota_slot_pool_exhausted")
            finally:
                release.set()
                response = await worker
            self.assertEqual(response["evidence"]["observed_state"], "verified_absent")
            self.registry.authorize(following, sign_claim(following, CLAIM_PRIVATE))
        self.assertEqual(self.db.execute("SELECT task_id FROM broker_slots").fetchone()[0], following.task_id)

    def test_reassigned_slot_is_quarantined_before_old_container_verification(self) -> None:
        self._configure_claim_binding(claim("prepare", {}))
        new_task = "9" * 32
        self.db.execute("UPDATE broker_tasks SET state = 'removed'")
        self.db.execute(
            "INSERT INTO broker_tasks(task_id, allocation_id, snapshot_digest, image_digest, profile, "
            "lease_generation, fencing_token_hash, state, updated_at, slot_id, slot_owner_token_hash) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, 'running', 0, 'slot', ?)",
            (new_task, "8" * 32, HASH, self.request.image_digest, self.request.resource_profile, "b" * 64, "d" * 64),
        )
        self.db.execute(
            "UPDATE broker_slots SET state = 'allocated', task_id = ?, allocation_id = ?, owner_token_hash = ?",
            (new_task, "8" * 32, "d" * 64),
        )
        self.db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, ?, ?, ?, ?, 'removed', NULL, NULL)",
            (TASK, ALLOCATION, self.request.image_digest, HASH, self.request.resource_profile, CONTAINER),
        )
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            for mode in ("inspect", "remove"):
                request = reconciliation_request(mode=mode, now=self.clock[0])
                view = self.registry.begin_reconciliation(
                    request.to_dict(), sign_reconciliation_request(request, SIGNER), request.issued_at,
                )
                self.assertEqual(view["binding"], "custody_unresolved")
                self.assertIsNotNone(self.db.execute(
                    "SELECT evidence_json FROM broker_reconciliation_requests WHERE request_id = ?",
                    (request.request_id,),
                ).fetchone()[0])
        with self.assertRaises(BrokerError) as refused:
            self.registry.begin_containment(TASK, allow_removed=True)
        self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        self.assertEqual(self.db.execute("SELECT state FROM broker_slots").fetchone()[0], "quarantined")
        self.assertEqual(self.db.execute(
            "SELECT state FROM broker_tasks WHERE task_id = ?", (new_task,),
        ).fetchone()[0], "uncertain")
        self.assertEqual({
            row["task_id"] for row in self.db.execute(
                "SELECT task_id FROM broker_operations WHERE kind = 'slot_recovery' AND state = 'uncertain'",
            )
        }, {TASK, new_task})

    def test_inconsistent_slot_ownership_cannot_be_treated_as_released(self) -> None:
        for state, owner in (("allocated", None), ("free", TASK), (None, None)):
            with self.subTest(state=state, owner=owner):
                if state is None:
                    self.db.execute("DELETE FROM broker_slots")
                else:
                    self.db.execute("UPDATE broker_slots SET state = ?, task_id = ?", (state, owner))
                request = reconciliation_request(mode="inspect", now=self.clock[0])
                with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                    view = self.registry.begin_reconciliation(
                        request.to_dict(), sign_reconciliation_request(request, SIGNER), request.issued_at,
                    )
                self.assertEqual(view["binding"], "custody_unresolved")
        self.db.execute("UPDATE broker_tasks SET slot_id = NULL")
        request = reconciliation_request(mode="remove", now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            view = self.registry.begin_reconciliation(
                request.to_dict(), sign_reconciliation_request(request, SIGNER), request.issued_at,
            )
        self.assertEqual(view["binding"], "custody_unresolved")

    def _configure_claim_binding(self, selected: TaskClaim) -> None:
        self.registry.config.image_digest = "sha256:" + selected.image_digest
        self.registry.config.profile = SimpleNamespace(name=selected.profile)
        self.registry.config.allowed_tools = frozenset()
        for column in ("project_id", "snapshot_id", "target_id", "plan_digest", "policy_decision_id", "approval_id"):
            self.db.execute(f"ALTER TABLE broker_tasks ADD COLUMN {column} TEXT")
        self.db.execute("ALTER TABLE broker_tasks ADD COLUMN policy_version INTEGER")
        for column in ("replay_nonce", "request_id", "request_digest", "claim_json", "claim_signature"):
            self.db.execute(f"ALTER TABLE broker_operations ADD COLUMN {column} TEXT")
        self.db.execute(
            "UPDATE broker_tasks SET project_id = ?, snapshot_id = ?, target_id = ?, plan_digest = ?, "
            "policy_decision_id = ?, policy_version = ?, approval_id = ?, fencing_token_hash = ? WHERE task_id = ?",
            (selected.project_id, selected.snapshot_id, selected.target_id, selected.plan_digest,
             selected.policy_decision_id, selected.policy_version, selected.approval_id,
             hashlib.sha256(selected.fencing_token.encode()).hexdigest(), TASK),
        )

    def test_claim_expiring_during_registry_admission_is_refused(self) -> None:
        selected = claim("status", {}, now=self.clock[0])
        self._configure_claim_binding(selected)
        for trigger in ("BEGIN IMMEDIATE", "INSERT INTO broker_operations"):
            with self.subTest(trigger=trigger):
                self.clock[0] = selected.issued_at
                self.db.set_trace_callback(
                    lambda sql: self.clock.__setitem__(0, selected.deadline) if sql.startswith(trigger) else None,
                )
                with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                    with self.assertRaises(BrokerError) as expired:
                        self.registry.authorize(selected, sign_claim(selected, CLAIM_PRIVATE))
                self.assertEqual(expired.exception.code, "claim_invalid")
                self.assertEqual(self.db.execute("SELECT count(*) FROM broker_operations").fetchone()[0], 0)
        self.db.set_trace_callback(None)
        self.clock[0] = selected.issued_at
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            self.registry.authorize(selected, sign_claim(selected, CLAIM_PRIVATE))
        self.assertEqual(self.db.execute("SELECT count(*) FROM broker_operations").fetchone()[0], 1)

    def test_unresolved_operation_blocks_another_instance_but_not_containment(self) -> None:
        selected = claim("status", {}, now=self.clock[0])
        self._configure_claim_binding(selected)
        other = object.__new__(BrokerRegistry)
        other.failure_code = None
        other.trust = RegistryTrust.COMPLETE
        other.config = self.registry.config
        other.connect = self.registry.connect
        self.db.execute(
            "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
            "VALUES (?, ?, ?, 'prepare', 'claimed', 0, 0)",
            (TASK, "2" * 32, "3" * 32),
        )
        for state in ("claimed", "running", "uncertain"):
            with self.subTest(state=state):
                self.db.execute("UPDATE broker_operations SET state = ?", (state,))
                with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
                    with self.assertRaises(BrokerError) as refused:
                        other.authorize(selected, sign_claim(selected, CLAIM_PRIVATE))
                self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        emergency = claim("terminate", {}, now=self.clock[0])
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            other.authorize(emergency, sign_claim(emergency, CLAIM_PRIVATE))
            other.begin_operation(emergency.operation_id)
        self.assertEqual(
            self.db.execute(
                "SELECT state FROM broker_operations WHERE operation_id = ?", (emergency.operation_id,),
            ).fetchone()[0],
            "running",
        )
        self.db.execute("UPDATE broker_operations SET state = 'completed'")
        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]):
            other.authorize(selected, sign_claim(selected, CLAIM_PRIVATE))
        self.assertEqual(self.db.execute("SELECT count(*) FROM broker_operations").fetchone()[0], 3)

    def test_preexisting_overlapping_claims_cannot_begin(self) -> None:
        for operation, kind in (("2" * 32, "prepare"), ("4" * 32, "start")):
            self.db.execute(
                "INSERT INTO broker_operations(task_id, operation_id, claim_id, kind, state, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'claimed', 0, 0)",
                (TASK, operation, operation, kind),
            )
        with self.assertRaises(BrokerError) as refused:
            self.registry.begin_operation("4" * 32)
        self.assertEqual(refused.exception.code, "worker_custody_unresolved")
        self.assertEqual(
            self.db.execute("SELECT state FROM broker_operations WHERE operation_id = ?", ("4" * 32,)).fetchone()[0],
            "claimed",
        )

    def test_concurrent_instances_admit_only_one_task_operation(self) -> None:
        selected = [claim("status", {}, now=self.clock[0]) for _ in range(2)]
        self._configure_claim_binding(selected[0])
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        path = Path(scratch.name) / "registry.sqlite3"
        with contextlib.closing(sqlite3.connect(path)) as database:
            self.db.backup(database)

        @contextlib.contextmanager
        def connect():
            connection = sqlite3.connect(path, timeout=5, isolation_level=None)
            connection.row_factory = sqlite3.Row
            try:
                yield connection
            finally:
                connection.close()

        registries = []
        for _ in selected:
            registry = object.__new__(BrokerRegistry)
            registry.failure_code = None
            registry.trust = RegistryTrust.COMPLETE
            registry.config = self.registry.config
            registry.connect = connect
            registries.append(registry)
        barrier = threading.Barrier(2)

        def authorize(index: int) -> str:
            barrier.wait(timeout=5)
            try:
                return registries[index].authorize(selected[index], sign_claim(selected[index], CLAIM_PRIVATE))
            except BrokerError as exc:
                return exc.code

        with patch("synai.broker.registry.time.time", side_effect=lambda: self.clock[0]), \
                ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(authorize, range(2)))
        self.assertEqual(sum(result == "worker_custody_unresolved" for result in results), 1)
        self.assertEqual(sum(len(result) == 64 for result in results), 1)
        with contextlib.closing(sqlite3.connect(path)) as database:
            self.assertEqual(database.execute("SELECT count(*) FROM broker_operations").fetchone()[0], 1)


class BrokerReconciliationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.selected = config(Path(self.temporary.name) / "broker")
        self.service = self._service()
        self.service.registry.initialize(storage_verified=True, provision=True, adopt_legacy=True)

    def _service(self) -> BrokerService:
        service = BrokerService(self.selected, lease_validator=_valid_lease)
        service.quota_manager = FakeQuotaManager(self.selected, service.registry)
        service.readiness = BrokerReadiness(True, True, {"workspace_quota": True}, ())
        service._started = True
        service.broker_identity = BROKER_IDENTITY
        runtime = service.runtime
        runtime.image_id = "image-id"
        runtime.emergency_containment_available = Mock(return_value=True)
        runtime._run = AsyncMock(return_value="")
        runtime._container_exists = AsyncMock(return_value=False)
        return service

    async def asyncTearDown(self) -> None:
        await self.service.close()
        self.temporary.cleanup()

    def _uncertain_task(
        self, *, container: str | bool | None = CONTAINER, start: bool = True, in_flight: bool = False,
    ) -> str | None:
        registry = self.service.registry
        prepare = claim("prepare", {})
        registry.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        registry.complete_operation(prepare.operation_id, "completed")
        registry.transition(TASK, "ready")
        root = self.service.quota_manager.create_task_root(TASK)
        root.close()
        workspace = self.service.task_paths(TASK).workspace
        workspace.mkdir(mode=0o700)
        (workspace / "output.txt").write_text("task data", encoding="utf-8")
        if start:
            started = claim("start", {})
            registry.authorize(started, sign_claim(started, CLAIM_PRIVATE))
            if container is not False:
                registry.reserve_container(TASK, ALLOCATION)
                if container is not None:
                    registry.bind_container(TASK, ALLOCATION, container)
            registry.transition(TASK, "running")
            if in_flight:
                return started.operation_id
            registry.complete_operation(started.operation_id, "completed")
            registry.transition(TASK, "uncertain")
        else:
            registry.transition(TASK, "uncertain")
        registry.quarantine_slot(TASK)
        return None

    def _info(self, *, running: bool, container_id: str = CONTAINER, labels: dict[str, str] | None = None) -> dict[str, Any]:
        record = self.service.registry.container_record(TASK)
        return {
            "Id": container_id,
            "Image": "image-id",
            "Config": {"Labels": labels or {
                "synai.broker.task": TASK,
                "synai.broker.allocation": ALLOCATION,
                "synai.broker.image-digest": record["image_digest"],
                "synai.broker.snapshot-digest": record["snapshot_digest"],
            }},
            "State": {"Running": running, "Status": "running" if running else "exited"},
        }

    def _slot_state(self) -> str:
        return self.service.registry.task_slot(TASK, allow_quarantined=True)["state"]

    def _assert_retained(self, evidence: dict[str, Any]) -> None:
        validate_evidence_shape(evidence)
        self.assertFalse(proves_release(evidence))
        self.assertEqual(self.service.registry.task(TASK)["state"], "uncertain")
        self.assertEqual(self._slot_state(), "quarantined")
        self.assertTrue(self.service.registry.has_quarantined_slots())

    async def test_verified_removal_releases_exact_slot_and_admits_next_task_after_restart(self) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime.inspect_recorded = AsyncMock(return_value=self._info(running=True))
        running = [True]

        async def run(*arguments: str, **_: object) -> str:
            if arguments[0] in {"stop", "kill"}:
                running[0] = False
            return ""

        runtime._run = AsyncMock(side_effect=run)
        runtime.inspect_recorded = AsyncMock(side_effect=lambda _task: self._info(running=running[0]))
        unrelated = Path(self.temporary.name) / "unrelated.txt"
        unrelated.write_text("keep", encoding="utf-8")
        task_root = self.service.task_paths(TASK, allow_quarantined=True).task_root
        self.assertTrue(task_root.exists())

        reply = await self.service.reconcile(payload(reconciliation_request()))

        evidence = validate_evidence_shape(reply["evidence"])
        self.assertTrue(proves_release(evidence))
        self.assertEqual(evidence["container_id"], CONTAINER)
        self.assertEqual(evidence["broker_identity"], BROKER_IDENTITY)
        self.assertEqual(evidence["cleanup_outcome"], "removed")
        self.assertEqual({item["state"] for item in evidence["operations"]}, {"completed"})
        rm_calls = [call.args for call in runtime._run.await_args_list if call.args[0] == "rm"]
        self.assertEqual(rm_calls, [("rm", CONTAINER)])
        runtime._container_exists.assert_awaited_with(CONTAINER)
        self.assertNotIn(UNRELATED_CONTAINER, str(runtime._run.await_args_list))
        self.assertEqual(self.service.registry.container_record(TASK)["lifecycle_state"], "removed")
        self.assertFalse(self.service.registry.has_quarantined_slots())
        self.assertFalse(task_root.exists())
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")

        # A fresh Broker lifecycle re-verifies absence and admits the next task into the slot.
        await self.service.close()
        self.service = self._service()
        self.service.registry.initialize(storage_verified=True)
        await self.service.recover()
        self.assertIsNone(self.service.registry.failure_code)
        following = claim("prepare", {}, task_id="2" * 32)
        following = following.__class__(**{
            **following.to_dict(), "allocation_id": "b" * 32, "audience": "synai-broker:" + "b" * 32,
        })
        self.service.registry.authorize(following, sign_claim(following, CLAIM_PRIVATE))
        self.assertEqual(self.service.registry.task_slot("2" * 32)["state"], "allocated")

    async def test_stopped_but_not_removed_container_keeps_slot(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        self.service.runtime._container_exists = AsyncMock(return_value=True)

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "cleanup_uncertain")
        self.assertEqual(evidence["cleanup_outcome"], "failed")
        self._assert_retained(evidence)
        self.assertEqual(self.service.registry.container_record(TASK)["lifecycle_state"], "quarantined")

    async def test_inspect_mode_reports_stopped_allocation_without_side_effects(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))

        evidence = (await self.service.reconcile(payload(reconciliation_request(mode="inspect"))))["evidence"]

        self.assertEqual(evidence["observed_state"], "verified_stopped_allocated")
        self.assertEqual(evidence["cleanup_outcome"], "not_requested")
        self.assertTrue(evidence["ownership_verified"])
        self.service.runtime._run.assert_not_awaited()
        self._assert_retained(evidence)
        self.assertTrue((self.service.task_paths(TASK, allow_quarantined=True).workspace / "output.txt").exists())

    async def test_inconclusive_inspection_keeps_slot(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(
            side_effect=BrokerError("container_inspection_invalid", "invalid", 502),
        )

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "inspection_inconclusive")
        self._assert_retained(evidence)
        self.service.runtime._run.assert_not_awaited()

    async def test_runtime_unavailable_during_cleanup_keeps_slot(self) -> None:
        self._uncertain_task()
        self.service.runtime.emergency_containment_available = Mock(return_value=False)

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)

    async def test_bare_runtime_error_is_not_proof_of_absence(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(side_effect=OSError("podman crashed"))
        self.service.runtime._container_exists = AsyncMock(side_effect=OSError("podman crashed"))

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)

    async def test_substituted_container_identity_is_refused_and_not_removed(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(
            return_value=self._info(running=False, container_id=UNRELATED_CONTAINER),
        )

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "ownership_mismatch")
        self.assertEqual(evidence["cleanup_outcome"], "refused")
        self.assertFalse(evidence["ownership_verified"])
        self._assert_retained(evidence)
        self.service.runtime._run.assert_not_awaited()

    async def test_reused_labels_on_other_allocation_are_refused(self) -> None:
        self._uncertain_task()
        record = self.service.registry.container_record(TASK)
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False, labels={
            "synai.broker.task": TASK, "synai.broker.allocation": "f" * 32,
            "synai.broker.image-digest": record["image_digest"],
            "synai.broker.snapshot-digest": record["snapshot_digest"],
        }))

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "ownership_mismatch")
        self._assert_retained(evidence)

    async def test_missing_ownership_record_after_start_is_refused(self) -> None:
        self._uncertain_task(container=False)

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["error_code"], "container_reservation_missing")
        self.assertEqual(evidence["cleanup_outcome"], "refused")
        self._assert_retained(evidence)

    async def test_reserved_container_without_recorded_identity_is_inconclusive(self) -> None:
        self._uncertain_task(container=None)
        request = reconciliation_request()
        evidence = (await self.service.reconcile(payload(request)))["evidence"]

        self.assertEqual(evidence["observed_state"], "inspection_inconclusive")
        self.assertEqual(evidence["error_code"], "container_identity_unrecorded")
        self._assert_retained(evidence)
        with self.assertRaises(BrokerError) as refused:
            self.service.registry.finish_reconciliation(request, "x" * 64)
        self.assertEqual(refused.exception.code, "reconciliation_fenced")

    async def test_never_created_allocation_is_released_from_write_ahead_ledger(self) -> None:
        self._uncertain_task(start=False)

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertTrue(proves_release(evidence))
        self.assertEqual(evidence["cleanup_outcome"], "never_created")
        self.assertIsNone(evidence["container_id"])
        self.service.runtime._run.assert_not_awaited()
        self.assertFalse(self.service.registry.has_quarantined_slots())

    async def test_cross_allocation_and_cross_task_requests_have_no_effect(self) -> None:
        self._uncertain_task()
        for request in (
            reconciliation_request(allocation_id="f" * 32),
            reconciliation_request(snapshot_digest="0" * 64),
            reconciliation_request(task_id="5" * 32),
        ):
            evidence = (await self.service.reconcile(payload(request)))["evidence"]
            self.assertEqual(evidence["observed_state"], "ownership_mismatch")
            self.assertFalse(proves_release(evidence))
        self.service.runtime._run.assert_not_awaited()
        self.assertEqual(self.service.registry.task(TASK)["lease_generation"], 1)
        self._assert_retained(evidence)

    async def test_forged_expired_and_replayed_requests_are_refused(self) -> None:
        self._uncertain_task()
        forged = payload(reconciliation_request(), Ed25519PrivateKey.generate())
        with self.assertRaises(BrokerError) as invalid:
            await self.service.reconcile(forged)
        self.assertEqual(invalid.exception.code, "reconciliation_signature_invalid")

        expired = payload(reconciliation_request(now=int(time.time()) - 300))
        with self.assertRaises(BrokerError) as stale:
            await self.service.reconcile(expired)
        self.assertEqual(stale.exception.code, "reconciliation_request_expired")

        tampered = payload(reconciliation_request())
        tampered.request["mode"] = "inspect"
        with self.assertRaises(BrokerError):
            await self.service.reconcile(tampered)

        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        once = payload(reconciliation_request(mode="inspect"))
        await self.service.reconcile(once)
        with self.assertRaises(BrokerError) as replayed:
            await self.service.reconcile(once)
        self.assertEqual(replayed.exception.code, "request_replayed")

    async def test_generation_must_increase_and_fences_old_claims(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        await self.service.reconcile(payload(reconciliation_request(mode="inspect", generation=3)))
        with self.assertRaises(BrokerError) as stale:
            await self.service.reconcile(payload(reconciliation_request(mode="inspect", generation=3)))
        self.assertEqual(stale.exception.code, "stale_fence")
        old = claim("remove", {}, generation=1)
        with self.assertRaises(BrokerError) as fenced:
            self.service.registry.authorize(old, sign_claim(old, CLAIM_PRIVATE))
        self.assertEqual(fenced.exception.code, "stale_fence")

    async def test_public_reconciliation_fence_preimage_never_authorizes_a_claim(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        request = reconciliation_request(mode="inspect", generation=3)
        await self.service.reconcile(payload(request))
        forged = dataclasses.replace(
            claim("remove", {}, generation=3), fencing_token=f"synai-reconciliation:{request.request_id}",
        )
        with self.assertRaises(BrokerError) as fenced:
            self.service.registry.authorize(forged, sign_claim(forged, CLAIM_PRIVATE))
        self.assertEqual(fenced.exception.code, "stale_fence")

    async def test_unverified_storage_keeps_removal_custody_unresolved(self) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        # Podman would answer "missing"; that answer is meaningless while its storage is unverified.
        runtime._container_exists = AsyncMock(return_value=False)
        self.service.quota_manager.runtime_containment_available = False
        evidence = (await self.service.reconcile(payload(reconciliation_request(generation=3))))["evidence"]
        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)
        self.service.quota_manager.runtime_containment_available = True
        with self.assertRaises(BrokerError) as refused:
            await self.service.reconcile(payload(reconciliation_request(generation=4)))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.assertNotIn("rm", [call.args[0] for call in runtime._run.await_args_list])
        runtime._container_exists.assert_not_awaited()

    async def test_unresolved_processes_never_prove_absence(self) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime._container_exists = AsyncMock(return_value=False)
        with patch.object(type(runtime), "processes_unresolved", new_callable=PropertyMock, return_value=True):
            evidence = (await self.service.reconcile(payload(reconciliation_request(generation=3))))["evidence"]
        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)
        runtime._container_exists.assert_not_awaited()

    def _expire_after_begin(self, request: ReconciliationRequest) -> None:
        begin = self.service.registry.begin_reconciliation

        def slow_begin(*arguments: Any) -> dict[str, object]:
            view = begin(*arguments)
            while time.time() < request.deadline:
                time.sleep(0.05)
            return view

        self.service.registry.begin_reconciliation = slow_begin

    async def test_request_expiring_before_removal_is_not_executed(self) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        request = reconciliation_request(now=int(time.time()) - 59)
        self._expire_after_begin(request)
        evidence = (await self.service.reconcile(payload(request)))["evidence"]
        self.assertEqual(evidence["error_code"], "reconciliation_request_expired")
        self._assert_retained(evidence)
        runtime._run.assert_not_awaited()

    async def test_expired_never_created_request_does_not_clean_or_release(self) -> None:
        self._uncertain_task(start=False)
        task_root = self.service.task_paths(TASK, allow_quarantined=True).task_root
        request = reconciliation_request(now=int(time.time()) - 59)
        self._expire_after_begin(request)
        evidence = (await self.service.reconcile(payload(request)))["evidence"]
        self.assertEqual(evidence["error_code"], "reconciliation_request_expired")
        self._assert_retained(evidence)
        self.assertTrue(task_root.exists())

    async def _assert_untrusted_absence_probe_retained(self, mode: str) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime.inspect_recorded = AsyncMock(side_effect=OSError("podman crashed"))

        async def missing_while_storage_changes(_container: str) -> bool:
            self.service.quota_manager.runtime_containment_available = False
            return False

        runtime._container_exists = AsyncMock(side_effect=missing_while_storage_changes)
        evidence = (await self.service.reconcile(payload(reconciliation_request(mode=mode))))["evidence"]
        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)
        runtime._container_exists.assert_awaited_once_with(CONTAINER)
        runtime._run.assert_not_awaited()

    async def test_trust_lost_during_absence_probe_is_not_absence(self) -> None:
        await self._assert_untrusted_absence_probe_retained("inspect")
        self.service.quota_manager.runtime_containment_available = True
        with self.assertRaises(BrokerError) as refused:
            await self.service.reconcile(payload(reconciliation_request(mode="remove", generation=3)))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.service.runtime._container_exists.assert_awaited_once_with(CONTAINER)
        self.service.runtime._run.assert_not_awaited()
        self.assertEqual(self._slot_state(), "quarantined")

    async def test_removal_cannot_use_absence_if_trust_is_lost_during_probe(self) -> None:
        await self._assert_untrusted_absence_probe_retained("remove")

    async def test_active_operation_or_held_task_lock_refuses_reconciliation(self) -> None:
        # A start operation is still in flight when Core's lease is revoked.
        operation_id = self._uncertain_task(in_flight=True)
        with self.assertRaises(BrokerError) as active:
            await self.service.reconcile(payload(reconciliation_request()))
        self.assertEqual(active.exception.code, "operation_active")
        self.assertEqual(self.service.registry.task(TASK)["state"], "running")
        self.service.registry.complete_operation(operation_id, "uncertain")
        self.service.registry.transition(TASK, "uncertain")
        self.service.registry.quarantine_slot(TASK)

        lock = self.service._task_locks.setdefault(TASK, asyncio.Lock())
        await lock.acquire()
        try:
            with self.assertRaises(BrokerError) as busy:
                await self.service.reconcile(payload(reconciliation_request()))
            self.assertEqual(busy.exception.code, "operation_active")
        finally:
            lock.release()
        self.assertEqual(self._slot_state(), "quarantined")

    async def test_cancellation_during_cleanup_keeps_quarantine(self) -> None:
        self._uncertain_task()
        self.service.runtime.remove_recorded = AsyncMock(side_effect=asyncio.CancelledError)

        with self.assertRaises(asyncio.CancelledError):
            await self.service.reconcile(payload(reconciliation_request()))

        self.assertEqual(self.service.registry.task(TASK)["state"], "uncertain")
        self.assertEqual(self._slot_state(), "quarantined")

    async def test_cleanup_exception_reports_uncertain_cleanup(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        self.service.quota_manager.clean_task_root = Mock(
            side_effect=BrokerError("filesystem_identity_changed", "substituted", 409),
        )

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "cleanup_uncertain")
        self.assertEqual(evidence["error_code"], "filesystem_identity_changed")
        self._assert_retained(evidence)

    async def test_broker_crash_during_termination_and_repeated_restart_stay_quarantined(self) -> None:
        self._uncertain_task()
        request = reconciliation_request()
        self.service.registry.begin_reconciliation(
            request.to_dict(), sign_reconciliation_request(request, SIGNER), int(time.time()),
        )
        self.assertEqual(self.service.registry.task(TASK)["state"], "cleaning_up")
        for _ in range(2):
            await self.service.close()
            self.service = self._service()
            self.service.registry.initialize(storage_verified=True)
            self.service.runtime.inspect_recorded = AsyncMock(
                side_effect=BrokerError("container_inspection_invalid", "invalid", 502),
            )
            await self.service.recover()
            self.assertEqual(self.service.registry.failure_code, "recovery_incomplete")
            self.assertEqual(self.service.registry.task(TASK)["state"], "uncertain")
            self.assertEqual(self._slot_state(), "quarantined")
            with self.assertRaises(BrokerError):
                self.service.registry.require_execution_authority()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        with self.assertRaises(BrokerError) as refused:
            await self.service.reconcile(payload(reconciliation_request(generation=3)))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.assertEqual(self._slot_state(), "quarantined")

    async def test_removed_slot_cannot_be_released_again_but_can_be_inspected(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        first = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]
        self.assertTrue(proves_release(first))

        self.service.runtime._container_exists = AsyncMock(return_value=True)
        with self.assertRaises(BrokerError) as refused:
            await self.service.reconcile(payload(reconciliation_request(generation=3)))
        self.assertEqual(refused.exception.code, "reconciliation_custody_unresolved")
        self.service.runtime._container_exists.assert_not_awaited()
        third = (await self.service.reconcile(payload(reconciliation_request(mode="inspect", generation=4))))["evidence"]
        self.assertEqual(third["observed_state"], "cleanup_uncertain")
        self.assertFalse(proves_release(third))

    async def test_evidence_tampering_is_detected(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        self.service.runtime._container_exists = AsyncMock(return_value=True)
        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]
        forged = dict(evidence, observed_state="verified_absent")
        with self.assertRaises(BrokerError):
            validate_evidence_shape(forged)
        resealed = seal_evidence(forged)
        self.assertFalse(proves_release(resealed))

    async def test_unready_or_unidentified_broker_refuses(self) -> None:
        self._uncertain_task()
        self.service.broker_identity = None
        with self.assertRaises(BrokerError) as unidentified:
            await self.service.reconcile(payload(reconciliation_request()))
        self.assertEqual(unidentified.exception.code, "broker_identity_unavailable")
        self.service.registry.failure_code = "registry_corrupt"
        self.service.broker_identity = BROKER_IDENTITY
        with self.assertRaises(BrokerError):
            await self.service.reconcile(payload(reconciliation_request()))
        self.service.registry.failure_code = None

    def test_route_requires_tls_and_binds_url_task_to_signed_request(self) -> None:
        body = payload(reconciliation_request()).model_dump()
        cleartext = TestClient(create_app(self.service)).post(f"/v1/tasks/{TASK}/reconciliation", json=body)
        self.assertEqual(cleartext.status_code, 426)
        client = TestClient(create_app(self.service), base_url="https://testserver")
        response = client.post(f"/v1/tasks/{'5' * 32}/reconciliation", json=body)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "task_binding_mismatch")
        extra = dict(body, unexpected=True)
        self.assertEqual(client.post(f"/v1/tasks/{TASK}/reconciliation", json=extra).status_code, 422)

if __name__ == "__main__":
    unittest.main()

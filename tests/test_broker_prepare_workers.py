from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import os
import sqlite3
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock, patch

import test_broker as fixtures
from synai.broker.app import BrokerService, OperationRequest
from synai.broker import filesystem as filesystem_module
from synai.broker import snapshots as snapshot_module
from synai.broker.protocol import BrokerError, canonical_json, sign_claim
from synai.broker.registry import BrokerRegistry
from synai.broker.runtime import RootlessPodmanRuntime
from synai.broker.workers import AuthorityWorkers
from synai.web.broker_adapter import _validate_result_schema


class BrokerLeaseFenceIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_does_not_start_after_registry_lock_expires_claim(self) -> None:
        for kind in ("prepare", "cancel"):
            with self.subTest(kind=kind):
                selected = fixtures.claim(kind, {})
                clock = [float(selected.issued_at)]
                service = object.__new__(BrokerService)
                service._closed = False
                service._started = True
                service.config = SimpleNamespace(
                    claim_key=fixtures.CLAIM_PUBLIC, profile=SimpleNamespace(operation_seconds=10, output_bytes=65536),
                )
                service.registry = Mock(failure_code=None)
                service.registry.task.return_value = {"state": "ready"}
                service.registry.begin_operation.side_effect = lambda _operation: clock.__setitem__(
                    0, float(selected.deadline),
                )
                service.readiness = SimpleNamespace(execution_available=True, checks={"workspace_quota": True})
                service.quota_manager = SimpleNamespace(verify_startup=Mock(), verified_slot_ids=frozenset())
                service.runtime = SimpleNamespace(storage_policy=SimpleNamespace(observed=None, failure_code=None))
                service.authority_workers = SimpleNamespace(run=AsyncMock(return_value=(True, ())))
                service._storage_assurance_lock = asyncio.Lock()
                service._task_locks = {}
                service.lease_validator = AsyncMock(return_value=True)
                service.operation_starter = None
                service.operation_outcome_recorder = None
                service.result_recorder = None
                service._finish_incomplete_preparation = Mock()
                service._execute = AsyncMock(return_value={"state": "ready"})
                service._execute_with_lease_monitor = AsyncMock(return_value={"state": "ready"})
                request = OperationRequest(
                    schema_version=1, claim=selected.to_dict(),
                    claim_signature=sign_claim(selected, fixtures.CLAIM_PRIVATE), kind=kind, arguments={},
                )
                with patch("synai.broker.app.time", SimpleNamespace(time=lambda: clock[0])):
                    with self.assertRaises(BrokerError) as expired:
                        await service.dispatch(request)
                self.assertEqual(expired.exception.code, "claim_invalid")
                service.registry.complete_operation.assert_called_once_with(
                    selected.operation_id, "failed_before_effects",
                )
                service._execute.assert_not_awaited()
                service._execute_with_lease_monitor.assert_not_awaited()

    async def test_expired_cleanup_inspection_cannot_remove_root_or_release_slot(self) -> None:
        selected = fixtures.claim("cancel", {})
        clock = [float(selected.issued_at)]
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.config = SimpleNamespace(
            claim_key=fixtures.CLAIM_PUBLIC, profile=SimpleNamespace(operation_seconds=10, output_bytes=65536),
        )
        service.registry = Mock(failure_code=None)
        def task_after_deadline(_task_id):
            clock[0] = float(selected.deadline)
            return {"state": "removed"}

        service.registry.task.side_effect = task_after_deadline
        service.quota_manager = Mock()
        service.quota_manager.verify_startup = Mock()
        service.runtime = SimpleNamespace(storage_policy=SimpleNamespace(observed=None, failure_code=None))
        service.readiness = SimpleNamespace(execution_available=True, checks={})
        service.authority_workers = SimpleNamespace(run=AsyncMock(return_value=(True, ())))
        service._storage_assurance_lock = asyncio.Lock()
        service._task_locks = {}
        service.lease_validator = AsyncMock(return_value=True)
        service.operation_starter = None
        service.operation_outcome_recorder = None

        async def execute(_claim, _arguments, _signature, _grant, mark_side_effect):
            mark_side_effect()
            return {"state": "removed", "cancelled_before_start": True}

        service._execute = execute
        service.result_recorder = None
        request = OperationRequest(
            schema_version=1, claim=selected.to_dict(),
            claim_signature=sign_claim(selected, fixtures.CLAIM_PRIVATE), kind="cancel", arguments={},
        )
        with patch("synai.broker.app.time", SimpleNamespace(time=lambda: clock[0], monotonic=lambda: 50.0)):
            with self.assertRaises(BrokerError) as expired:
                await service.dispatch(request)
        self.assertEqual(expired.exception.code, "claim_invalid")
        service.quota_manager.remove_empty_task_root.assert_not_called()
        service.registry.release_slot.assert_not_called()

    async def test_normal_cleanup_keeps_operation_running_until_slot_release_finishes(self) -> None:
        selected = fixtures.claim("cancel", {})
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.config = SimpleNamespace(
            claim_key=fixtures.CLAIM_PUBLIC, profile=SimpleNamespace(operation_seconds=10, output_bytes=65536),
        )
        service.registry = Mock(failure_code=None)
        service.registry.task.return_value = {"state": "removed"}
        service.quota_manager = SimpleNamespace(verify_startup=Mock())
        service.runtime = SimpleNamespace(storage_policy=SimpleNamespace(observed=None, failure_code=None))
        service.readiness = SimpleNamespace(execution_available=True, checks={})
        service.authority_workers = SimpleNamespace(run=AsyncMock(return_value=(True, ())))
        service._storage_assurance_lock = asyncio.Lock()
        service._task_locks = {}
        service.lease_validator = AsyncMock(return_value=True)
        service.operation_starter = None
        service.operation_outcome_recorder = None
        stages: list[str] = []

        async def record(_claim, _signature, _envelope):
            stages.append("record")

        service.result_recorder = record

        async def execute(_claim, _arguments, _signature, _grant, mark_side_effect):
            mark_side_effect()
            return {"state": "removed", "cancelled_before_start": True}

        async def release(_claim, _signature, _audit):
            stages.append("release")
            service.registry.complete_operation.assert_not_called()
            service.registry.release_slot(
                _claim.task_id, "proof", operation_id=_claim.operation_id,
                result_json=_audit, deadline=_claim.deadline,
            )

        service._execute = execute
        service.release_task_slot = release
        request = OperationRequest(
            schema_version=1, claim=selected.to_dict(),
            claim_signature=sign_claim(selected, fixtures.CLAIM_PRIVATE), kind="cancel", arguments={},
        )
        result = await service.dispatch(request)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(stages, ["release", "record"])
        service.registry.complete_operation.assert_not_called()
        service.registry.release_slot.assert_called_once()

    async def test_result_publication_holds_task_custody_until_durable_outcome(self) -> None:
        prepare, start = fixtures.claim("prepare", {}), fixtures.claim("start", {})
        publishing, release, started = asyncio.Event(), asyncio.Event(), asyncio.Event()
        service = object.__new__(BrokerService)
        service._closed = False
        service._started = True
        service.config = SimpleNamespace(
            claim_key=fixtures.CLAIM_PUBLIC, profile=SimpleNamespace(operation_seconds=10, output_bytes=65536),
        )
        service.registry = Mock(failure_code=None)
        service.registry.task.return_value = {"state": "ready"}
        service.readiness = SimpleNamespace(execution_available=True, checks={"workspace_quota": True})
        service.quota_manager = SimpleNamespace(verify_startup=Mock(), verified_slot_ids=frozenset())
        service.runtime = SimpleNamespace(storage_policy=SimpleNamespace(observed=None, failure_code=None))
        service.authority_workers = SimpleNamespace(run=AsyncMock(return_value=(True, ())))
        service._storage_assurance_lock = asyncio.Lock()
        service._task_locks = {}
        service.lease_validator = AsyncMock(return_value=True)
        service.operation_starter = None
        service.operation_outcome_recorder = None
        service._finish_incomplete_preparation = Mock()

        async def execute(selected, _arguments, _signature, _grant, mark_side_effect):
            mark_side_effect()
            if selected.tool_kind == "start":
                started.set()
            return {"state": "ready"}

        async def record(selected, _signature, _envelope):
            if selected.tool_kind == "prepare":
                publishing.set()
                await release.wait()
                raise BrokerError("result_unavailable", "Result publication failed.", 503)

        service._execute_with_lease_monitor = execute
        service.result_recorder = record

        def request(selected):
            return OperationRequest(
                schema_version=1, claim=selected.to_dict(),
                claim_signature=sign_claim(selected, fixtures.CLAIM_PRIVATE),
                kind=selected.tool_kind, arguments={},
            )

        preparation = asyncio.create_task(service.dispatch(request(prepare)))
        followup = None
        try:
            await asyncio.wait_for(publishing.wait(), 1)
            followup = asyncio.create_task(service.dispatch(request(start)))
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(started.wait(), 0.1)
        finally:
            release.set()
            await asyncio.gather(preparation, *([] if followup is None else [followup]), return_exceptions=True)

    async def test_emergency_cancellation_never_cleans_unresolved_worker_state(self) -> None:
        for kind, container in (("cancel", None), ("terminate", {"lifecycle_state": "owned"})):
            with self.subTest(kind=kind):
                service = object.__new__(BrokerService)
                service.registry = Mock()
                service.registry.task.return_value = {"state": "ready" if container is None else "running"}
                service.registry.task_has_other_unresolved_operations.return_value = True
                service.registry.container_record.return_value = container
                service.quota_manager = Mock()
                service.runtime = SimpleNamespace(
                    terminate_owned=AsyncMock(return_value="stopped"), wait_cancelled_operation=AsyncMock(),
                )
                effects: list[bool] = []
                selected = fixtures.claim(kind, {})
                with self.assertRaises(BrokerError) as refused:
                    await service._execute_scoped(selected, {}, "signature", None, lambda: effects.append(True), None)
                self.assertEqual(refused.exception.code, "worker_custody_unresolved")
                service.quota_manager.clean_task_root.assert_not_called()
                service.registry.mark_slot_release_pending.assert_not_called()
                service.runtime.terminate_owned.assert_not_awaited()
                self.assertFalse(effects)

    async def test_cancel_rechecks_authority_before_cleanup(self) -> None:
        for reason in ("expired", "revoked"):
            with self.subTest(reason=reason):
                selected = fixtures.claim("cancel", {})
                clock = [float(selected.issued_at)]
                service = object.__new__(BrokerService)
                service.registry = Mock()
                service.registry.task.return_value = {"state": "ready"}
                service.registry.task_has_other_unresolved_operations.return_value = False
                service.registry.container_record.return_value = None
                if reason == "expired":
                    service.registry.task.side_effect = lambda _task: (
                        clock.__setitem__(0, float(selected.deadline)) or {"state": "ready"}
                    )
                service._require_operation_lease = AsyncMock(
                    side_effect=BrokerError("stale_fence", "Revoked.", 409) if reason == "revoked" else None,
                )
                service.quota_manager = Mock()
                fake_time = SimpleNamespace(time=lambda: clock[0], monotonic=lambda: 50.0)
                with patch("synai.broker.app.time", fake_time):
                    with self.assertRaises(BrokerError) as refused:
                        await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
                self.assertEqual(refused.exception.code, "claim_invalid" if reason == "expired" else "stale_fence")
                service.registry.transition.assert_not_called()
                service.quota_manager.clean_task_root.assert_not_called()

    async def test_cancel_deadline_stops_workspace_removal_before_slot_release(self) -> None:
        selected = fixtures.claim("cancel", {})
        clock = [float(selected.issued_at)]
        service = object.__new__(BrokerService)
        service.registry = Mock()
        service.registry.task.return_value = {"state": "ready"}
        service.registry.task_has_other_unresolved_operations.return_value = False
        service.registry.container_record.return_value = None
        service._require_operation_lease = AsyncMock()
        service.quota_manager = Mock()

        def cleanup(_task_id, *, before_remove):
            clock[0] = float(selected.deadline)
            before_remove()

        service.quota_manager.clean_task_root.side_effect = cleanup
        effects: list[bool] = []
        with patch("synai.broker.app.time", SimpleNamespace(time=lambda: clock[0], monotonic=lambda: 50.0)):
            with self.assertRaises(BrokerError) as expired:
                await service._execute_scoped(selected, {}, "signature", None, lambda: effects.append(True), None)
        self.assertEqual(expired.exception.code, "claim_invalid")
        self.assertTrue(effects)
        service.registry.mark_slot_release_pending.assert_not_called()
        self.assertNotIn((selected.task_id, "removed"), [call.args for call in service.registry.transition.call_args_list])

    async def test_runtime_cleanup_rechecks_authority_after_blocking_inspection(self) -> None:
        for operation in ("terminate", "remove"):
            with self.subTest(operation=operation):
                runtime = object.__new__(RootlessPodmanRuntime)
                runtime._containment_locks = {}
                runtime.storage_containment_check = None
                runtime.registry = Mock()
                runtime.registry.owned_container.return_value = {
                    "container_id": "c" * 64, "lifecycle_state": "owned" if operation == "terminate" else "terminated",
                }
                runtime.inspect_owned = AsyncMock(return_value={"State": {"Running": True}})
                runtime._run = AsyncMock()

                async def revoked():
                    raise BrokerError("stale_fence", "Revoked during inspection.", 409)

                with self.assertRaises(BrokerError) as refused:
                    if operation == "terminate":
                        await runtime.terminate_owned("1" * 32, authorize=revoked)
                    else:
                        await runtime.remove_owned("1" * 32, authorize=revoked)
                self.assertEqual(refused.exception.code, "stale_fence")
                runtime._run.assert_not_awaited()
                runtime.registry.mark_container.assert_not_called()

    async def test_terminate_without_container_never_deletes_workspace(self) -> None:
        service = object.__new__(BrokerService)
        service.registry = Mock()
        service.registry.task.return_value = {"state": "ready"}
        service.registry.task_has_other_unresolved_operations.return_value = False
        service.registry.container_record.return_value = None
        service.quota_manager = Mock()
        selected = fixtures.claim("terminate", {})
        with self.assertRaises(BrokerError) as refused:
            await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(refused.exception.code, "container_not_owned")
        service.registry.transition.assert_not_called()
        service.quota_manager.clean_task_root.assert_not_called()

    def test_cancel_before_start_result_matches_adapter_contract(self) -> None:
        selected = fixtures.claim("cancel", {})
        _validate_result_schema(selected, "cancel", {}, {"state": "removed", "cancelled_before_start": True})

    async def test_completion_rechecks_custody_and_lease_before_termination(self) -> None:
        service = object.__new__(BrokerService)
        service.registry = Mock()
        service.registry.task.return_value = {"state": "running"}
        service._require_operation_lease = AsyncMock()
        service.runtime = SimpleNamespace(terminate_owned=AsyncMock(return_value="stopped"))
        selected = fixtures.claim("complete", {})
        result = await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(result["state"], "completed")
        service.registry.require_running_operation_custody.assert_called_with(selected.task_id, selected.operation_id)
        self.assertEqual(service._require_operation_lease.await_count, 2)
        service.registry.transition.assert_called_once_with(selected.task_id, "completed")

    async def test_monitor_containment_attempt_is_an_effect(self) -> None:
        service = object.__new__(BrokerService)
        service.lease_validator = AsyncMock(return_value=True)
        service.runtime = SimpleNamespace(terminate_owned=AsyncMock(return_value="stopped"))
        service.registry = Mock()
        service._execute = AsyncMock(side_effect=lambda *_args: asyncio.Event().wait())
        entered = asyncio.Event()

        async def pending(*_args):
            entered.set()
            await asyncio.Event().wait()

        service._execute.side_effect = pending
        effects: list[bool] = []
        operation = asyncio.create_task(service._execute_with_lease_monitor(
            fixtures.claim("status", {}), "signature", {}, None, lambda: effects.append(True),
        ))
        await asyncio.wait_for(entered.wait(), 1)
        operation.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await operation
        service.runtime.terminate_owned.assert_awaited_once()
        self.assertEqual(effects, [True])

    async def test_cancellation_can_clean_after_other_operations_settle(self) -> None:
        service = object.__new__(BrokerService)
        service.registry = Mock()
        service.registry.task.return_value = {"state": "ready"}
        service.registry.task_has_other_unresolved_operations.return_value = False
        service.registry.container_record.return_value = None
        service._require_operation_lease = AsyncMock()
        service.quota_manager = Mock()
        selected = fixtures.claim("cancel", {})
        result = await service._execute_scoped(selected, {}, "signature", None, lambda: None, None)
        self.assertEqual(result["state"], "removed")
        service.quota_manager.clean_task_root.assert_called_once_with(selected.task_id, before_remove=ANY)
        service.registry.mark_slot_release_pending.assert_called_once()

    def test_expiry_or_cancellation_during_root_creation_prevents_late_staging_writes(self) -> None:
        manifest = {"project_id": "2" * 32, "snapshot_id": "3" * 32, "total_bytes": 0, "files": []}
        provenance = SimpleNamespace(
            project_id=manifest["project_id"], snapshot_id=manifest["snapshot_id"],
            snapshot_digest=hashlib.sha256(canonical_json(manifest)).hexdigest(),
            import_operation_id="4" * 32, validate=lambda: None,
        )
        deadline = 100.0
        for reason in ("expired", "cancelled"):
            with self.subTest(reason=reason):
                clock = [deadline - 1]
                cancelled = threading.Event()
                root, staging = Mock(), Mock()
                root.fd = 10

                def create_staging(_name):
                    if reason == "expired":
                        clock[0] = deadline
                    else:
                        cancelled.set()
                    return contextlib.nullcontext(staging)

                root.mkdir.side_effect = create_staging
                fake_os = SimpleNamespace(
                    listdir=Mock(return_value=[]),
                    fstatvfs=Mock(return_value=SimpleNamespace(f_bavail=4096, f_frsize=4096)),
                )
                with patch.object(snapshot_module, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
                        patch.object(snapshot_module, "os", fake_os), \
                        patch.object(snapshot_module, "directory_access", return_value=contextlib.nullcontext(root)), \
                        patch.object(snapshot_module, "validate_snapshot"), \
                        patch.object(snapshot_module, "write_new", side_effect=AssertionError("late metadata write")) as write:
                    with self.assertRaises(BrokerError) as refused:
                        snapshot_module.stage_snapshot(
                            root, manifest, {}, provenance, deadline=deadline, cancelled=cancelled.is_set,
                        )
                self.assertEqual(refused.exception.code, "snapshot_deadline" if reason == "expired" else "snapshot_cancelled")
                write.assert_not_called()

    def test_partial_metadata_write_stops_after_cancellation(self) -> None:
        cancelled = threading.Event()
        directory = Mock(file_verifier=None)
        directory.open.return_value = 10

        def partial_write(_fd, _data):
            cancelled.set()
            return 1

        with patch.object(filesystem_module.os, "write", side_effect=partial_write) as write, \
                patch.object(filesystem_module.os, "close"):
            with self.assertRaises(BrokerError) as refused:
                filesystem_module.write_new(
                    directory, "manifest.json", b"metadata", before_write=lambda: snapshot_module._check_import_authority(
                        float("inf"), cancelled.is_set,
                    ),
                )
        self.assertEqual(refused.exception.code, "snapshot_cancelled")
        self.assertEqual(write.call_count, 1)

    async def test_fractional_claim_expiry_cannot_extend_snapshot_staging(self) -> None:
        selected = replace(fixtures.claim("prepare", {}), deadline=1001)
        clock = {"wall": 1000.9, "monotonic": 500.0}

        async def fetch(**_kwargs):
            clock["wall"] += 0.2
            clock["monotonic"] += 0.2
            return {}, {}

        async def run(callback, *, authorize):
            await authorize()
            return callback()

        service = object.__new__(BrokerService)
        service.snapshot_retriever = SimpleNamespace(fetch_exact=fetch)
        service.core_client = None
        service.registry = Mock()
        service.quota_manager = SimpleNamespace(create_task_root=lambda _task: contextlib.nullcontext(object()))
        service.authority_workers = SimpleNamespace(run=run)
        service._require_operation_lease = AsyncMock()
        effects: list[bool] = []
        fake_time = SimpleNamespace(time=lambda: clock["wall"], monotonic=lambda: clock["monotonic"])
        with patch("synai.broker.app.time", fake_time), patch("synai.broker.app.validate_snapshot"), \
                patch("synai.broker.app.SnapshotProvenance.from_claim"), \
                patch("synai.broker.app.stage_snapshot") as stage:
            with self.assertRaises(BrokerError) as expired:
                await service._execute_scoped(selected, {}, "signature", None, lambda: effects.append(True), None)
        self.assertEqual(expired.exception.code, "snapshot_deadline")
        self.assertEqual(effects, [])
        stage.assert_not_called()

    async def test_cancel_resistant_snapshot_fetch_cannot_start_staging(self) -> None:
        service = object.__new__(BrokerService)
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_error = RuntimeError("lease check failed")

        async def fetch(**_kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                asyncio.current_task().uncancel()
                await release.wait()
                return {}, {}

        async def run(callback):
            return callback()

        service.snapshot_retriever = SimpleNamespace(fetch_exact=fetch)
        service.core_client = None
        service.quota_manager = SimpleNamespace(
            verify_startup=lambda: (True, ()), create_task_root=lambda _task: contextlib.nullcontext(object()),
        )
        service.authority_workers = SimpleNamespace(run=run)
        service.runtime = SimpleNamespace(storage_policy=SimpleNamespace(observed=None, failure_code=None))
        service.registry = Mock()
        service._storage_assurance_lock = asyncio.Lock()
        service.lease_validator = AsyncMock(side_effect=original_error)
        effects = []
        with patch("synai.broker.app.validate_snapshot"), \
                patch("synai.broker.app.SnapshotProvenance.from_claim"), \
                patch("synai.broker.app.stage_snapshot") as stage:
            operation = asyncio.create_task(service._execute_with_lease_monitor(
                fixtures.claim("prepare", {}), "signature", {}, None, lambda: effects.append(True),
            ))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                await asyncio.wait_for(cancelled.wait(), 4)
                self.assertFalse(operation.done())
            finally:
                release.set()
                with self.assertRaises(RuntimeError) as rejected:
                    await operation
            self.assertIs(rejected.exception, original_error)
            stage.assert_not_called()
            self.assertEqual(effects, [])

    async def test_revocation_during_fetch_is_checked_before_staging(self) -> None:
        service = object.__new__(BrokerService)
        service.snapshot_retriever = SimpleNamespace(fetch_exact=AsyncMock(return_value=({}, {})))
        service.core_client = None
        service.lease_validator = AsyncMock(return_value=False)
        service.registry = Mock()
        effects = []
        with patch("synai.broker.app.validate_snapshot"), patch("synai.broker.app.stage_snapshot") as stage:
            with self.assertRaises(BrokerError) as rejected:
                await service._execute_scoped(
                    fixtures.claim("prepare", {}), {}, "signature", None, lambda: effects.append(True), None,
                )
        self.assertEqual(rejected.exception.code, "stale_fence")
        stage.assert_not_called()
        self.assertEqual(effects, [])

    async def test_staging_wait_rechecks_revocation_and_cancellation_before_thread_start(self) -> None:
        for reason in ("revoked", "cancelled"):
            with self.subTest(reason=reason):
                service = object.__new__(BrokerService)
                service.snapshot_retriever = SimpleNamespace(fetch_exact=AsyncMock(return_value=({}, {})))
                service.core_client = None
                service.registry = Mock()
                service.quota_manager = SimpleNamespace(
                    create_task_root=lambda _task: contextlib.nullcontext(object()),
                )
                service.authority_workers = AuthorityWorkers(lambda _code: None)
                live = [True]
                service.lease_validator = AsyncMock(side_effect=lambda *_args: live[0])
                cancelled = threading.Event()
                queued = asyncio.Event()
                await service.authority_workers._lock.acquire()
                with patch("synai.broker.app.validate_snapshot"), \
                        patch("synai.broker.app.SnapshotProvenance.from_claim"), \
                        patch("synai.broker.app.stage_snapshot") as stage:
                    operation = asyncio.create_task(service._execute_scoped(
                        fixtures.claim("prepare", {}), {}, "signature", None, queued.set, cancelled,
                    ))
                    try:
                        await asyncio.wait_for(queued.wait(), 1)
                        if reason == "revoked":
                            live[0] = False
                        else:
                            cancelled.set()
                    finally:
                        service.authority_workers._lock.release()
                    with self.assertRaises(BrokerError if reason == "revoked" else asyncio.CancelledError):
                        await operation
                    stage.assert_not_called()
                await service.authority_workers.close()

    async def test_staging_fence_preserves_success_and_checks_the_physical_worker(self) -> None:
        for cancel_before_thread in (False, True):
            with self.subTest(cancel_before_thread=cancel_before_thread):
                service = object.__new__(BrokerService)
                service.snapshot_retriever = SimpleNamespace(fetch_exact=AsyncMock(return_value=({}, {})))
                service.core_client = None
                service.registry = Mock()
                service.quota_manager = SimpleNamespace(
                    create_task_root=lambda _task: contextlib.nullcontext(object()),
                )
                service.authority_workers = AuthorityWorkers(lambda _code: None)
                service.lease_validator = AsyncMock(return_value=True)
                cancelled = threading.Event()
                entered, release = asyncio.Event(), asyncio.Event()
                execute = service.authority_workers._execute

                async def delayed(check):
                    entered.set()
                    await release.wait()
                    return await execute(check)

                with patch("synai.broker.app.validate_snapshot"), \
                        patch("synai.broker.app.SnapshotProvenance.from_claim"), \
                        patch("synai.broker.app.stage_snapshot") as stage, \
                        patch.object(service.authority_workers, "_execute", side_effect=delayed):
                    operation = asyncio.create_task(service._execute_scoped(
                        fixtures.claim("prepare", {}), {}, "signature", None, lambda: None, cancelled,
                    ))
                    try:
                        await asyncio.wait_for(entered.wait(), 1)
                        if cancel_before_thread:
                            cancelled.set()
                    finally:
                        release.set()
                    if cancel_before_thread:
                        with self.assertRaises(asyncio.CancelledError):
                            await operation
                        stage.assert_not_called()
                    else:
                        self.assertEqual((await operation)["state"], "ready")
                        stage.assert_called_once()
                await service.authority_workers.close()

    async def test_cancel_resistant_container_creation_cannot_start_after_containment(self) -> None:
        service = object.__new__(BrokerService)
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_error = RuntimeError("lease check failed")

        async def create(*_args):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                asyncio.current_task().uncancel()
                await release.wait()
                return "d" * 64

        async def run(callback):
            return callback()

        service.readiness = SimpleNamespace(execution_available=True)
        service.quota_manager = SimpleNamespace(verify_startup=lambda: (True, ()))
        service.authority_workers = SimpleNamespace(run=run)
        service.runtime = SimpleNamespace(
            storage_policy=SimpleNamespace(observed=None, failure_code=None),
            create_task=create, start_owned=AsyncMock(), terminate_owned=AsyncMock(),
        )
        service.registry = Mock()
        service.task_paths = Mock(return_value=SimpleNamespace(workspace=object()))
        service._storage_assurance_lock = asyncio.Lock()
        service.lease_validator = AsyncMock(side_effect=original_error)
        claim = fixtures.claim("start", {})
        operation = asyncio.create_task(service._execute_with_lease_monitor(
            claim, "signature", {}, None, lambda: None,
        ))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(cancelled.wait(), 4)
            service.runtime.terminate_owned.assert_awaited_once()
            self.assertFalse(operation.done())
        finally:
            release.set()
            with self.assertRaises(RuntimeError) as rejected:
                await operation
        self.assertIs(rejected.exception, original_error)
        service.registry.bind_quarantined_container.assert_called_once_with(claim.task_id, claim.allocation_id, "d" * 64)
        service.registry.bind_container.assert_not_called()
        service.runtime.start_owned.assert_not_awaited()
        service.registry.mark_container.assert_called_with(claim.task_id, "quarantined")

    async def test_late_container_identity_survives_failed_containment_quarantine(self) -> None:
        service = object.__new__(BrokerService)
        claim = fixtures.claim("start", {})
        db = sqlite3.connect(":memory:", isolation_level=None)
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.execute("CREATE TABLE broker_tasks (task_id TEXT PRIMARY KEY, state TEXT, updated_at INTEGER)")
        db.execute(
            "CREATE TABLE broker_containers (task_id TEXT PRIMARY KEY, allocation_id TEXT, "
            "container_id TEXT, lifecycle_state TEXT, termination_evidence TEXT, cleanup_evidence TEXT)"
        )
        db.execute("INSERT INTO broker_tasks VALUES (?, 'ready', 0)", (claim.task_id,))
        db.execute(
            "INSERT INTO broker_containers VALUES (?, ?, NULL, 'allocating', NULL, NULL)",
            (claim.task_id, claim.allocation_id),
        )
        registry = object.__new__(BrokerRegistry)

        @contextlib.contextmanager
        def connect():
            yield db

        registry.connect = connect
        registry.reserve_container = Mock()
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_error = RuntimeError("lease check failed")

        async def create(*_args):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                asyncio.current_task().uncancel()
                await release.wait()
                return "d" * 64

        async def run(callback):
            return callback()

        service.readiness = SimpleNamespace(execution_available=True)
        service.quota_manager = SimpleNamespace(verify_startup=lambda: (True, ()))
        service.authority_workers = SimpleNamespace(run=run)
        service.runtime = SimpleNamespace(
            storage_policy=SimpleNamespace(observed=None, failure_code=None),
            create_task=create, start_owned=AsyncMock(),
            terminate_owned=AsyncMock(side_effect=BrokerError(
                "container_quarantined", "No bound identity.", 409,
            )),
        )
        service.registry = registry
        service.task_paths = Mock(return_value=SimpleNamespace(workspace=object()))
        service._storage_assurance_lock = asyncio.Lock()
        service.lease_validator = AsyncMock(side_effect=original_error)
        operation = asyncio.create_task(service._execute_with_lease_monitor(
            claim, "signature", {}, None, lambda: None,
        ))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(cancelled.wait(), 4)
            service.runtime.terminate_owned.assert_awaited_once()
            self.assertEqual(db.execute("SELECT lifecycle_state FROM broker_containers").fetchone()[0], "quarantined")
        finally:
            release.set()
            with self.assertRaises(RuntimeError) as rejected:
                await operation
        self.assertIs(rejected.exception, original_error)
        container = db.execute("SELECT container_id, lifecycle_state FROM broker_containers").fetchone()
        self.assertEqual((container["container_id"], container["lifecycle_state"]), ("d" * 64, "quarantined"))
        self.assertEqual(db.execute("SELECT state FROM broker_tasks").fetchone()[0], "uncertain")
        service.runtime.start_owned.assert_not_awaited()
        for allocation, container_id, code in (
            ("f" * 32, "e" * 64, "container_ownership_invalid"),
            (claim.allocation_id, "e" * 64, "container_ownership_invalid"),
            (claim.allocation_id, "../bad", "runtime_response_invalid"),
        ):
            with self.subTest(allocation=allocation, container_id=container_id):
                with self.assertRaises(BrokerError) as refused:
                    registry.bind_quarantined_container(claim.task_id, allocation, container_id)
                self.assertEqual(refused.exception.code, code)
        self.assertEqual(db.execute("SELECT container_id FROM broker_containers").fetchone()[0], "d" * 64)

    async def test_cancel_resistant_start_cannot_report_running_after_containment(self) -> None:
        service = object.__new__(BrokerService)
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original_error = RuntimeError("lease check failed")

        async def start(_task_id, *, authorize):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                asyncio.current_task().uncancel()
                await release.wait()

        async def run(callback):
            return callback()

        service.readiness = SimpleNamespace(execution_available=True)
        service.quota_manager = SimpleNamespace(verify_startup=lambda: (True, ()))
        service.authority_workers = SimpleNamespace(run=run)
        service.runtime = SimpleNamespace(
            storage_policy=SimpleNamespace(observed=None, failure_code=None),
            create_task=AsyncMock(return_value="d" * 64), start_owned=start,
            terminate_owned=AsyncMock(),
        )
        service.registry = Mock()
        service.task_paths = Mock(return_value=SimpleNamespace(workspace=object()))
        service._storage_assurance_lock = asyncio.Lock()
        service.lease_validator = AsyncMock(side_effect=[True, original_error])
        claim = fixtures.claim("start", {})
        operation = asyncio.create_task(service._execute_with_lease_monitor(
            claim, "signature", {}, None, lambda: None,
        ))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(cancelled.wait(), 4)
            service.runtime.terminate_owned.assert_awaited_once()
            self.assertFalse(operation.done())
        finally:
            release.set()
            with self.assertRaises(RuntimeError) as rejected:
                await operation
        self.assertIs(rejected.exception, original_error)
        service.registry.mark_container.assert_called_with(claim.task_id, "quarantined")
        service.registry.transition.assert_called_once_with(claim.task_id, "uncertain")

    async def test_revocation_during_container_creation_prevents_start(self) -> None:
        service = object.__new__(BrokerService)
        service.readiness = SimpleNamespace(execution_available=True)
        service.runtime = SimpleNamespace(
            create_task=AsyncMock(return_value="d" * 64), start_owned=AsyncMock(),
        )
        service.registry = Mock()
        service.task_paths = Mock(return_value=SimpleNamespace(workspace=object()))
        service.lease_validator = AsyncMock(side_effect=[True, False])
        claim = fixtures.claim("start", {})
        self.assertTrue(await service.lease_validator(claim, "signature"))

        with self.assertRaises(BrokerError) as rejected:
            await service._execute(claim, {}, "signature", None, lambda: None, threading.Event())
        self.assertEqual(rejected.exception.code, "stale_fence")
        service.runtime.start_owned.assert_not_awaited()
        service.registry.mark_container.assert_called_with(claim.task_id, "quarantined")
        service.registry.transition.assert_called_once_with(claim.task_id, "uncertain")

        service.registry.reset_mock()
        expired_claim = replace(claim, deadline=0)
        with self.assertRaises(BrokerError) as expired:
            await service._execute(expired_claim, {}, "signature", None, lambda: None, threading.Event())
        self.assertEqual(expired.exception.code, "claim_invalid")
        service.runtime.start_owned.assert_not_awaited()
        self.assertEqual(service.lease_validator.await_count, 2)
        service.registry.transition.assert_called_once_with(claim.task_id, "uncertain")

    async def test_start_gate_rechecks_authority_and_contains_late_revocation(self) -> None:
        for phase in ("before_start", "after_start", "containment_failure"):
            with self.subTest(phase=phase):
                claim = fixtures.claim("start", {})
                service = object.__new__(BrokerService)
                runtime = object.__new__(RootlessPodmanRuntime)
                registry = Mock()
                registry.owned_container.return_value = {"container_id": "d" * 64}
                runtime.registry = registry
                runtime._containment_locks = {}
                runtime._require_accepted_execution_source = Mock()
                runtime.create_task = AsyncMock(return_value="d" * 64)
                runtime._terminate_container = AsyncMock(return_value="termination-evidence")
                if phase == "containment_failure":
                    runtime._terminate_container.side_effect = BrokerError(
                        "containment_failed", "Exact containment failed.", 503,
                    )
                entered, release = asyncio.Event(), asyncio.Event()
                live = [True]

                async def inspect(_task_id):
                    if phase == "before_start" and not entered.is_set():
                        entered.set()
                        await release.wait()
                    return {"State": {"Running": True}}

                async def run(*_args, **_kwargs):
                    if phase in {"after_start", "containment_failure"}:
                        entered.set()
                        await release.wait()
                    return b""

                runtime.inspect_owned = AsyncMock(side_effect=inspect)
                runtime._run = AsyncMock(side_effect=run)
                service.readiness = SimpleNamespace(execution_available=True)
                service.registry = registry
                service.runtime = runtime
                service.task_paths = Mock(return_value=SimpleNamespace(workspace=object()))
                service.lease_validator = AsyncMock(side_effect=lambda *_args: live[0])
                operation = asyncio.create_task(service._execute(
                    claim, {}, "signature", None, lambda: None, threading.Event(),
                ))
                try:
                    await asyncio.wait_for(entered.wait(), 1)
                    live[0] = False
                finally:
                    release.set()
                with self.assertRaises(BrokerError) as refused:
                    await operation
                self.assertEqual(refused.exception.code, "stale_fence")
                if phase == "before_start":
                    runtime._run.assert_not_awaited()
                    runtime._terminate_container.assert_not_awaited()
                else:
                    runtime._run.assert_awaited_once()
                    runtime._terminate_container.assert_awaited_once_with(claim.task_id, recovery=False)
                    if phase == "containment_failure":
                        self.assertTrue(any("containment_failed" in note for note in refused.exception.__notes__))
                registry.mark_container.assert_called_with(claim.task_id, "quarantined")
                registry.transition.assert_called_once_with(claim.task_id, "uncertain")


class PrepareWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await fixtures.BrokerServiceTests.asyncSetUp(self)
        initial = fixtures.claim("prepare", {})
        self.claim = replace(
            initial, snapshot_digest=self.snapshots.prepare_manifest(initial.snapshot_id),
        )
        self.payload = OperationRequest(
            schema_version=1, claim=self.claim.to_dict(),
            claim_signature=sign_claim(self.claim, fixtures.CLAIM_PRIVATE),
            kind="prepare", arguments={},
        )

    async def asyncTearDown(self) -> None:
        await fixtures.BrokerServiceTests.asyncTearDown(self)

    async def test_staging_runs_off_loop_with_the_shared_worker_owner(self) -> None:
        loop_thread = threading.get_ident()
        stage_thread = []
        real_stage = fixtures.stage_snapshot

        def stage(*args, **kwargs):
            stage_thread.append(threading.get_ident())
            self.assertEqual(self.service.authority_workers.status()["in_flight"], 1)
            return real_stage(*args, **kwargs)

        with patch("synai.broker.app.stage_snapshot", side_effect=stage):
            result = await self.service.dispatch(self.payload)
        self.assertEqual(result["result"]["state"], "ready")
        self.assertNotEqual(stage_thread, [loop_thread])
        self.assertEqual(len(stage_thread), 1)
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)

    async def test_repeat_cancellation_joins_staging_before_closing_its_directory(self) -> None:
        entered = asyncio.Event()
        release = threading.Event()
        finished = threading.Event()
        roots = []
        loop = asyncio.get_running_loop()

        def stage(root, *_args, **_kwargs):
            roots.append(root)
            loop.call_soon_threadsafe(entered.set)
            try:
                if not release.wait(3):
                    raise RuntimeError("fixture staging barrier expired")
                os.fstat(root.fd)
            finally:
                finished.set()

        with patch("synai.broker.app.stage_snapshot", side_effect=stage):
            operation = asyncio.create_task(self.service.dispatch(self.payload))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                operation.cancel()
                await asyncio.sleep(0.01)
                operation.cancel()
                await asyncio.sleep(0.01)
                self.assertFalse(operation.done())
                self.assertFalse(finished.is_set())
                os.fstat(roots[0].fd)
                self.assertEqual(self.service.authority_workers.status()["in_flight"], 1)
                self.assertNotEqual(
                    self.service.registry.task_slot(
                        self.claim.task_id, allow_quarantined=True,
                    )["state"], "free",
                )
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await operation
        self.assertTrue(finished.is_set())
        self.assertEqual(roots[0]._chain, [])
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "uncertain")

    async def test_lease_revoked_while_staging_never_records_ready_or_releases_slot(self) -> None:
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        revoked = False
        real_stage = fixtures.stage_snapshot

        async def lease(*_args):
            return not revoked

        def stage(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise RuntimeError("fixture staging barrier expired")
            return real_stage(*args, **kwargs)

        self.service.lease_validator = AsyncMock(side_effect=lease)
        with patch("synai.broker.app.stage_snapshot", side_effect=stage):
            operation = asyncio.create_task(self.service.dispatch(self.payload))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                revoked = True
            finally:
                release.set()
                with self.assertRaises(BrokerError) as rejected:
                    await operation
        self.assertEqual(rejected.exception.code, "stale_fence")
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "uncertain")
        self.assertNotEqual(
            self.service.registry.task_slot(
                self.claim.task_id, allow_quarantined=True,
            )["state"], "free",
        )
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)

    async def test_worker_enospc_preserves_import_error_mapping_and_quarantine(self) -> None:
        with patch(
            "synai.broker.app.stage_snapshot",
            side_effect=OSError(errno.ENOSPC, "disposable staging exhaustion"),
        ):
            with self.assertRaises(BrokerError) as rejected:
                await self.service.dispatch(self.payload)
        self.assertEqual(rejected.exception.code, "snapshot_import_failed")
        self.assertEqual(rejected.exception.status_code, 507)
        self.assertEqual(
            self.service.registry.task_slot(
                self.claim.task_id, allow_quarantined=True,
            )["state"], "quarantined",
        )

    async def test_stalled_staging_latches_uncertainty_but_keeps_ownership_until_join(self) -> None:
        entered = asyncio.Event()
        release = threading.Event()
        roots = []
        loop = asyncio.get_running_loop()

        def stage(root, *_args, **_kwargs):
            roots.append(root)
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise RuntimeError("fixture staging barrier expired")
            os.fstat(root.fd)

        with patch("synai.broker.app.stage_snapshot", side_effect=stage):
            operation = asyncio.create_task(self.service.dispatch(self.payload))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                await asyncio.sleep(1.1)
                self.assertFalse(operation.done())
                self.assertTrue(self.service.authority_workers.unresolved)
                self.assertFalse(self.service.readiness.execution_available)
                self.assertEqual(self.service.authority_workers.status()["in_flight"], 1)
                os.fstat(roots[0].fd)
            finally:
                release.set()
                with self.assertRaises(BrokerError) as rejected:
                    await operation
        self.assertEqual(rejected.exception.code, "authority_worker_verification_unresolved")
        self.assertEqual(roots[0]._chain, [])
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "uncertain")
        self.assertNotEqual(
            self.service.registry.task_slot(
                self.claim.task_id, allow_quarantined=True,
            )["state"], "free",
        )

    async def _monitor_error_during_retrieval(self, error: Exception) -> None:
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def fetch(**_kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
                raise

        async def lease(*_args):
            if entered.is_set():
                raise error
            return True

        self.service.snapshot_retriever.fetch_exact = AsyncMock(side_effect=fetch)
        self.service.lease_validator = AsyncMock(side_effect=lease)
        with patch("synai.broker.app.stage_snapshot") as stage:
            operation = asyncio.create_task(self.service.dispatch(self.payload))
            try:
                await asyncio.wait_for(cancelled.wait(), 5)
                self.assertFalse(operation.done())
                self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "preparing")
                operation.cancel()
                await asyncio.sleep(0)
                operation.cancel()
                await asyncio.sleep(0)
                self.assertFalse(operation.done())
                stage.assert_not_called()
            finally:
                release.set()
                with self.assertRaises(type(error)) as rejected:
                    await operation
        self.assertIs(rejected.exception, error)
        stage.assert_not_called()
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "failed")
        with self.service.registry.connect() as connection:
            recorded = connection.execute(
                "SELECT state FROM broker_operations WHERE operation_id = ?",
                (self.claim.operation_id,),
            ).fetchone()
        self.assertEqual(recorded["state"], "failed_before_effects")
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)

    async def test_periodic_broker_error_joins_retrieval_and_preserves_original_error(self) -> None:
        await self._monitor_error_during_retrieval(
            BrokerError("lease_authority_unavailable", "injected monitor failure", 503),
        )

    async def test_unexpected_periodic_error_joins_retrieval_and_preserves_original_error(self) -> None:
        await self._monitor_error_during_retrieval(RuntimeError("injected unexpected monitor failure"))
        error = RuntimeError("original monitor error")

        async def pending(*_args):
            await asyncio.Event().wait()

        self.service.lease_validator = AsyncMock(side_effect=error)
        with (
            patch.object(self.service, "_execute", side_effect=pending),
            patch.object(
                self.service.runtime, "terminate_owned",
                side_effect=BrokerError("containment_failed", "sensitive runtime stderr", 503),
            ),
            patch.object(
                self.service.registry, "mark_container",
                side_effect=OSError("sensitive cleanup details"),
            ),
            patch.object(
                self.service, "_diagnostic_error",
                side_effect=ValueError("sensitive diagnostic details"),
            ),
        ):
            with self.assertRaises(RuntimeError) as rejected:
                await self.service._execute_with_lease_monitor(
                    fixtures.claim("status", {}), "", {}, None, lambda: None,
                )
        self.assertIs(rejected.exception, error)
        self.assertIn("operation_containment: type=BrokerError; code=containment_failed", error.__notes__)
        self.assertIn("operation_cleanup: type=OSError; code=unavailable", error.__notes__)
        self.assertIn("cleanup_diagnostic: type=ValueError; code=unavailable", error.__notes__)
        self.assertTrue(all(len(note) < 200 and "sensitive" not in note for note in error.__notes__))

    async def test_join_failure_and_real_logger_failure_attach_bounded_notes(self) -> None:
        entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        original = RuntimeError("sensitive original monitor details")
        joined = BrokerError("joined_failure/\n" + "x" * 80, "sensitive joined details", 503)
        owned = []

        async def pending(*_args):
            owned.append(asyncio.current_task())
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
                raise joined

        async def lease(*_args):
            self.assertTrue(entered.is_set())
            raise original

        self.service.lease_validator = AsyncMock(side_effect=lease)
        with (
            patch.object(self.service, "_execute", side_effect=pending),
            patch.object(
                self.service.runtime, "terminate_owned",
                side_effect=OSError("sensitive non-BrokerError containment details"),
            ) as terminate,
            patch("synai.broker.app.logger.error", side_effect=ValueError("sensitive logger details")) as log,
        ):
            monitor = asyncio.create_task(self.service._execute_with_lease_monitor(
                fixtures.claim("status", {}), "", {}, None, lambda: None,
            ))
            try:
                await asyncio.wait_for(cancelled.wait(), 5)
                self.assertFalse(monitor.done())
                self.assertFalse(owned[0].done())
            finally:
                release.set()
                with self.assertRaises(RuntimeError) as rejected:
                    await monitor
            terminate.assert_awaited_once()
            log.assert_called_once_with("Monitored operation containment remained unresolved")
        self.assertIs(rejected.exception, original)
        self.assertTrue(owned[0].done())
        self.assertIs(owned[0].exception(), joined)
        self.assertEqual(original.__notes__, [
            "operation_join: type=BrokerError; code=" + ("joined_failure__" + "x" * 80)[:64],
            "operation_cleanup: type=OSError; code=unavailable",
            "cleanup_diagnostic: type=ValueError; code=diagnostic_emission_failed",
        ])
        self.assertTrue(all(len(note) < 200 and "sensitive" not in note for note in original.__notes__))
        self.assertEqual(self.service.last_diagnostic_failure["error_type"], "ValueError")
        self.assertFalse(self.service.last_diagnostic_failure["durable"])
        self.assertIn("diagnostic_emission_failed", self.service.readiness.reasons)
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)

    async def test_repeated_cancellation_during_failing_containment_retains_join_and_notes(self) -> None:
        cancelled, containment_entered = asyncio.Event(), asyncio.Event()
        release_operation, release_containment = asyncio.Event(), asyncio.Event()
        containment_failed = asyncio.Event()
        original = RuntimeError("sensitive original monitor details")
        containment = BrokerError("containment/\n" + "y" * 80, "sensitive runtime details", 503)
        owned = []

        async def pending(*_args):
            owned.append(asyncio.current_task())
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release_operation.wait()
                raise

        async def terminate(*_args):
            containment_entered.set()
            await release_containment.wait()
            raise containment

        def quarantine(*_args):
            containment_failed.set()
            raise OSError("sensitive quarantine details")

        self.service.lease_validator = AsyncMock(side_effect=original)
        with (
            patch.object(self.service, "_execute", side_effect=pending),
            patch.object(self.service.runtime, "terminate_owned", side_effect=terminate) as terminate_mock,
            patch.object(self.service.registry, "mark_container", side_effect=quarantine),
            patch("synai.broker.app.logger.error"),
        ):
            monitor = asyncio.create_task(self.service._execute_with_lease_monitor(
                fixtures.claim("status", {}), "", {}, None, lambda: None,
            ))
            try:
                await asyncio.wait_for(containment_entered.wait(), 5)
                await asyncio.wait_for(cancelled.wait(), 1)
                for _ in range(2):
                    monitor.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(monitor.done())
                    self.assertFalse(containment_failed.is_set())
                    self.assertFalse(owned[0].done())
                release_containment.set()
                await asyncio.wait_for(containment_failed.wait(), 1)
                monitor.cancel()
                await asyncio.sleep(0)
                self.assertFalse(monitor.done())
                self.assertFalse(owned[0].done())
            finally:
                release_containment.set()
                release_operation.set()
                with self.assertRaises(RuntimeError) as rejected:
                    await monitor
            terminate_mock.assert_awaited_once()
        self.assertIs(rejected.exception, original)
        self.assertTrue(owned[0].cancelled())
        self.assertCountEqual(original.__notes__, [
            "operation_join_interrupted: type=CancelledError; code=unavailable",
            "operation_containment: type=BrokerError; code=" + ("containment__" + "y" * 80)[:64],
            "operation_cleanup: type=OSError; code=unavailable",
        ])
        self.assertTrue(all(len(note) < 200 and "sensitive" not in note for note in original.__notes__))
        self.assertEqual(self.service.authority_workers.status()["in_flight"], 0)

    async def _assert_failed_publication_is_fenced(self) -> None:
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "uncertain")
        self.assertEqual(
            self.service.registry.task_slot(
                self.claim.task_id, allow_quarantined=True,
            )["state"], "quarantined",
        )
        start = replace(
            fixtures.claim("start", {}), snapshot_digest=self.claim.snapshot_digest,
        )
        with patch.object(self.service.runtime, "create_task", new_callable=AsyncMock) as launch:
            with self.assertRaises(BrokerError):
                await self.service.dispatch(OperationRequest(
                    schema_version=1, claim=start.to_dict(),
                    claim_signature=sign_claim(start, fixtures.CLAIM_PRIVATE),
                    kind="start", arguments={},
                ))
            launch.assert_not_awaited()
        restarted = fixtures.BrokerRegistry(self.selected)
        try:
            restarted.initialize(storage_verified=True, provision=True, adopt_legacy=True)
            self.assertEqual(restarted.task(self.claim.task_id)["state"], "uncertain")
            self.assertEqual(
                restarted.task_slot(self.claim.task_id, allow_quarantined=True)["state"],
                "quarantined",
            )
        finally:
            restarted.close()

    async def test_result_recorder_failure_after_ready_quarantines_and_survives_restart(self) -> None:
        error = BrokerError("result_authority_unavailable", "injected result failure", 503)

        async def record(*_args):
            self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "ready")
            raise error

        self.service.result_recorder = AsyncMock(side_effect=record)
        with self.assertRaises(BrokerError) as rejected:
            await self.service.dispatch(self.payload)
        self.assertIs(rejected.exception, error)
        await self._assert_failed_publication_is_fenced()

    async def test_result_recorder_cancellation_after_ready_quarantines_and_survives_restart(self) -> None:
        entered = asyncio.Event()

        async def record(*_args):
            self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "ready")
            entered.set()
            await asyncio.Event().wait()

        self.service.result_recorder = AsyncMock(side_effect=record)
        operation = asyncio.create_task(self.service.dispatch(self.payload))
        await asyncio.wait_for(entered.wait(), 2)
        operation.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await operation
        await self._assert_failed_publication_is_fenced()

    async def test_failed_publication_does_not_rewind_concurrent_cleanup_state(self) -> None:
        async def record(*_args):
            self.service.registry.transition(self.claim.task_id, "cleaning_up")
            raise OSError("injected result failure during cleanup")

        self.service.result_recorder = AsyncMock(side_effect=record)
        with self.assertRaises(OSError):
            await self.service.dispatch(self.payload)
        self.assertEqual(self.service.registry.task(self.claim.task_id)["state"], "cleaning_up")
        self.assertEqual(
            self.service.registry.task_slot(
                self.claim.task_id, allow_quarantined=True,
            )["state"], "quarantined",
        )

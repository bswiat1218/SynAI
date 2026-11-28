from __future__ import annotations

import asyncio
import errno
import os
import threading
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import test_broker as fixtures
from synai.broker.app import OperationRequest
from synai.broker.protocol import BrokerError, sign_claim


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

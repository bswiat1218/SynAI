from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from synai.broker.app import BrokerService, ReconciliationPayload, create_app
from synai.broker.config import BrokerReadiness
from synai.broker.protocol import BrokerError, sign_claim
from synai.broker.reconciliation import (
    ReconciliationRequest,
    proves_release,
    seal_evidence,
    sign_reconciliation_request,
    validate_evidence_shape,
)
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
            registry.complete_operation(started.operation_id, "uncertain")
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
        self.assertEqual({item["state"] for item in evidence["operations"]}, {"completed", "reconciled"})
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

        evidence = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]

        self.assertEqual(evidence["observed_state"], "inspection_inconclusive")
        self.assertEqual(evidence["error_code"], "container_identity_unrecorded")
        self._assert_retained(evidence)
        with self.assertRaises(BrokerError) as refused:
            self.service.registry.finish_reconciliation(TASK, ALLOCATION, evidence["request_id"], "x" * 64)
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

    async def test_unverified_storage_or_unresolved_processes_never_prove_absence(self) -> None:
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
        with patch.object(type(runtime), "processes_unresolved", new_callable=PropertyMock, return_value=True):
            evidence = (await self.service.reconcile(payload(reconciliation_request(generation=4))))["evidence"]
        self.assertEqual(evidence["observed_state"], "runtime_unavailable")
        self._assert_retained(evidence)
        self.assertNotIn("rm", [call.args[0] for call in runtime._run.await_args_list])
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

    async def test_trust_lost_during_absence_probe_is_not_absence(self) -> None:
        self._uncertain_task()
        runtime = self.service.runtime
        runtime.inspect_recorded = AsyncMock(side_effect=OSError("podman crashed"))

        async def missing_while_storage_changes(_container: str) -> bool:
            self.service.quota_manager.runtime_containment_available = False
            return False

        runtime._container_exists = AsyncMock(side_effect=missing_while_storage_changes)
        for mode, generation in (("inspect", 3), ("remove", 4)):
            self.service.quota_manager.runtime_containment_available = True
            evidence = (await self.service.reconcile(
                payload(reconciliation_request(mode=mode, generation=generation)),
            ))["evidence"]
            self.assertEqual(evidence["observed_state"], "runtime_unavailable", mode)
            self._assert_retained(evidence)
        self.assertNotIn("rm", [call.args[0] for call in runtime._run.await_args_list])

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
        evidence = (await self.service.reconcile(payload(reconciliation_request(generation=3))))["evidence"]
        self.assertTrue(proves_release(evidence))

    async def test_repeated_reconciliation_after_removal_is_idempotent_and_reverifies(self) -> None:
        self._uncertain_task()
        self.service.runtime.inspect_recorded = AsyncMock(return_value=self._info(running=False))
        first = (await self.service.reconcile(payload(reconciliation_request())))["evidence"]
        self.assertTrue(proves_release(first))

        second = (await self.service.reconcile(payload(reconciliation_request(generation=3))))["evidence"]
        self.assertTrue(proves_release(second))
        self.service.runtime._container_exists = AsyncMock(return_value=True)
        third = (await self.service.reconcile(payload(reconciliation_request(generation=4))))["evidence"]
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

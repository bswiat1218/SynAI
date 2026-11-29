"""Phase 13F-D Core reconciliation of uncertain production tasks from Broker evidence.

Execution and reconciliation use the deterministic ``tests.broker_double.FakeBroker``; no
container, Podman runtime or host resource is touched. These tests are protocol evidence
for Core's evidence verification and slot retention, not real-host cleanup evidence.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from synai.broker.reconciliation import ReconciliationRequest, seal_evidence
from synai.web import task_reconciliation
from synai.web.app import create_app
from synai.web.broker_adapter import BrokerTransportRejected, DisabledBrokerTransport
from synai.web.config import WebConfig
from synai.web.distributed import DistributedError
from synai.web.task_reconciliation import TaskReconciliationService
from tests.test_production_tasks import ProductionTaskHarness, ScriptedProvider
from tests.test_web_distributed import ORIGIN, PASSWORD, _Provider

BROKER_IDENTITY = "d" * 64


class ReconciliationHarness(ProductionTaskHarness):
    def setUp(self) -> None:
        super().setUp()
        self.offset = 0
        self.broker.clock = lambda: time.time() + self.offset
        self.service = TaskReconciliationService(
            self.tasks, self.authority, self.broker, broker_identity=BROKER_IDENTITY,
            clock=lambda: time.time() + self.offset,
        )

    def uncertain(self, key="create-key-0001", faults=None):
        self.broker.faults = faults or {"verify": "crash_after_start"}
        task_id, _ = self.approved(key)
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.slot_holder(), task_id)
        self.broker.faults = {}
        return task_id

    def request(self, task_id, mode="remove", confirm=None):
        return self.run_async(self.service.request_evidence(
            task_id, mode=mode, principal_token_hash=self.web_principal, confirm_task_id=confirm or task_id,
        ))

    def decide(self, task_id, evidence_id, decision="release", key="decision-key-00001"):
        return self.service.decide(
            task_id, evidence_id=evidence_id, decision=decision, idempotency_key=key,
            principal_token_hash=self.web_principal, confirm_task_id=task_id,
        )

    def assert_retained(self, task_id, outcome, code=None):
        self.assertFalse(outcome["releasable"], outcome)
        if code is not None:
            self.assertEqual(outcome["error_code"], code, outcome)
        self.assertEqual(self.tasks.task(task_id)["state"], "uncertain")
        self.assertEqual(self.slot_holder(), task_id)
        if outcome["evidence_id"] is not None:
            with self.assertRaises(DistributedError) as refused:
                self.decide(task_id, outcome["evidence_id"], key=f"refused-{outcome['request_id']}")
            self.assertEqual(refused.exception.status_code, 409)
            self.assertEqual(self.slot_holder(), task_id)

    def assert_next_task_blocked(self, key):
        other, _ = self.approved(key)
        report = self.run_async(self.runner.execute(other))
        self.assertEqual(report["failure_code"], "execution_slot_busy", report)


class SuccessfulRecoveryTests(ReconciliationHarness):
    def test_exact_removal_releases_the_slot_and_admits_the_next_task(self):
        task_id = self.uncertain()
        broker_task = self.broker.tasks[task_id]
        self.assertTrue(broker_task["container"])
        view = self.service.inspect(task_id)
        self.assertIn("execution_slot_held", view["remaining_uncertainty"])
        self.assertIn("allocation_removal_unproven", view["remaining_uncertainty"])
        self.assertIsNone(view["releasable_evidence_id"])
        self.assertEqual(self.broker.reconcile_requests, [])  # inspection is read-only
        # A read-only Broker observation never releases the slot, even when ownership is verified.
        inspected = self.request(task_id, mode="inspect")
        self.assertEqual(inspected["observed_state"], "verified_running")
        self.assert_retained(task_id, inspected, "inspection_only")
        self.assertTrue(broker_task["container"])
        self.assert_next_task_blocked("blocked-key-0001")

        removed = self.request(task_id)
        self.assertTrue(removed["releasable"], removed)
        self.assertEqual((removed["observed_state"], removed["cleanup_outcome"]), ("verified_absent", "removed"))
        self.assertFalse(broker_task["container"])
        # Proof alone does not release: an explicit operator decision is required.
        self.assertEqual(self.slot_holder(), task_id)
        view = self.service.inspect(task_id)
        self.assertEqual(view["releasable_evidence_id"], removed["evidence_id"])
        outcome = self.decide(task_id, removed["evidence_id"])
        self.assertEqual((outcome["state"], outcome["released"]), ("failed", True))
        self.assertIsNone(self.slot_holder())
        task = self.tasks.task(task_id)
        self.assertEqual(task["state"], "failed")
        self.assertEqual(self.service.inspect(task_id)["unresolved_operations"], [])
        self.assertFalse({"issued", "running", "uncertain"} & set(self.claim_states(task_id)))
        actions = [item["action"] for item in self.service.inspect(task_id)["audit"]]
        # Newest first: release, removal evidence, the refused release on inspection evidence, inspection.
        self.assertEqual(actions, [
            "decision_release", "evidence_received", "evidence_requested",
            "decision_release", "evidence_received", "evidence_requested",
        ])
        # No uncertain work was replayed, and a captured old claim is fenced at the Broker.
        captured = next(r for r in self.broker.requests if r["kind"] == "verify")
        self.broker.seen_claims.clear()
        with self.assertRaises(BrokerTransportRejected) as stale:
            self.run_async(self.broker.submit(captured))
        self.assertEqual(stale.exception.code, "stale_fence")
        # The exact allocation is gone; only now is a subsequent task admitted.
        self.provider = ScriptedProvider()
        self.runner = self.make_runner()
        other, _ = self.approved("next-key-00001")
        report = self.run_async(self.runner.execute(other))
        self.assertEqual(report["state"], "completed", report)
        self.assertIsNone(self.slot_holder())

    def test_timeout_and_connection_loss_after_dispatch_are_recoverable(self):
        for index, faults in enumerate(({"start": "hang"}, {"start": "drop_reply"}, {"start": "hang_after_start"})):
            self.setUp()
            self.adapter.operation_timeout = 0.2
            task_id = self.uncertain(f"loss-key-{index:05d}", faults)
            removed = self.request(task_id)
            self.assertTrue(removed["releasable"], (faults, removed))
            expected = "never_created" if faults["start"] == "hang" else "removed"
            self.assertEqual(removed["cleanup_outcome"], expected, faults)
            self.decide(task_id, removed["evidence_id"])
            self.assertIsNone(self.slot_holder())

    def test_revocation_while_running_is_reconciled_only_by_removal(self):
        task_id, _ = self.approved()
        self.provider.on_step = lambda: self.registry.revoke_device(self.foundation.device_id)
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "uncertain")
        self.assertEqual(self.slot_holder(), task_id)
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"], removed)
        self.decide(task_id, removed["evidence_id"])
        self.assertIsNone(self.slot_holder())


class RetainedSlotTests(ReconciliationHarness):
    def test_unsuccessful_cleanup_never_releases_the_slot(self):
        task_id = self.uncertain()
        for fault, observed in (
            ("stop_only", "verified_stopped_allocated"), ("remove_fails", "cleanup_uncertain"),
            ("inconclusive", "inspection_inconclusive"), ("runtime_unavailable", "runtime_unavailable"),
            ("cleanup_exception", "cleanup_uncertain"),
        ):
            self.broker.reconcile_fault = fault
            outcome = self.request(task_id)
            self.assertEqual(outcome["observed_state"], observed, fault)
            self.assert_retained(task_id, outcome)
        for fault, code in (("unavailable", "broker_unreachable"), ("drop", "broker_connection_lost")):
            self.broker.reconcile_fault = fault
            self.assert_retained(task_id, self.request(task_id), code)
        self.assert_next_task_blocked("blocked-key-0002")
        # Removal happened during the dropped reply; a fresh request re-verifies absence.
        self.broker.reconcile_fault = None
        recovered = self.request(task_id)
        self.assertEqual(recovered["cleanup_outcome"], "removed")
        self.decide(task_id, recovered["evidence_id"])
        self.assertIsNone(self.slot_holder())

    def test_hung_broker_and_cancellation_during_cleanup_keep_the_slot(self):
        task_id = self.uncertain()
        self.broker.reconcile_fault = "hang"
        with mock.patch.object(task_reconciliation, "REQUEST_LIFETIME_SECONDS", 1):
            self.assert_retained(task_id, self.request(task_id), "broker_reconciliation_timeout")

        async def cancel():
            pending = asyncio.ensure_future(self.service.request_evidence(
                task_id, mode="remove", principal_token_hash=self.web_principal, confirm_task_id=task_id,
            ))
            await asyncio.sleep(0.05)
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending

        self.run_async(cancel())
        requests = self.service.inspect(task_id)["requests"]
        self.assertEqual(requests[-1]["error_code"], "reconciliation_cancelled")
        self.assertEqual(self.slot_holder(), task_id)

    def test_active_broker_operation_refuses_reconciliation(self):
        task_id = self.uncertain()
        record = next(iter(self.broker.operations[task_id].values()))
        state, record["state"] = record["state"], "running"
        self.assert_retained(task_id, self.request(task_id), "operation_active")
        record["state"] = state

    def test_disabled_transport_keeps_reconciliation_unavailable(self):
        task_id = self.uncertain()
        disabled = TaskReconciliationService(
            self.tasks, self.authority, DisabledBrokerTransport(), broker_identity=BROKER_IDENTITY,
        )
        outcome = self.run_async(disabled.request_evidence(
            task_id, mode="remove", principal_token_hash=self.web_principal, confirm_task_id=task_id,
        ))
        self.assert_retained(task_id, outcome, "production_broker_not_qualified")

    def test_broker_task_without_records_cannot_be_released(self):
        task_id = self.uncertain()
        del self.broker.tasks[task_id]
        outcome = self.request(task_id)
        self.assertEqual(outcome["observed_state"], "ownership_mismatch")
        self.assert_retained(task_id, outcome, "task_unknown")


class EvidenceVerificationTests(ReconciliationHarness):
    def forged(self, task_id, change, code):
        self.broker.evidence_override = change
        outcome = self.request(task_id)
        self.broker.evidence_override = None
        self.assert_retained(task_id, outcome, code)
        return outcome

    def test_forged_stale_and_cross_bound_evidence_is_refused(self):
        task_id = self.uncertain()
        reseal = lambda **changes: (lambda evidence: seal_evidence({**evidence, **changes}))  # noqa: E731
        cases = [
            (lambda evidence: {**evidence, "container_id": "e" * 64}, "reconciliation_evidence_invalid"),
            (lambda evidence: {**evidence, "unexpected": 1}, "reconciliation_evidence_invalid"),
            (reseal(task_id="0" * 32), "evidence_binding_mismatch"),
            (reseal(allocation_id="1" * 32), "evidence_binding_mismatch"),
            (reseal(snapshot_digest="2" * 64), "evidence_binding_mismatch"),
            (reseal(request_id="3" * 32), "evidence_binding_mismatch"),
            (reseal(lease_generation=99), "evidence_binding_mismatch"),
            (reseal(broker_identity="4" * 64), "broker_identity_mismatch"),
            (reseal(observed_at=int(time.time()) - 600), "evidence_stale"),
            (reseal(observed_at=int(time.time()) + 600), "evidence_stale"),
            (reseal(fencing_token_hash="5" * 64), "evidence_fence_mismatch"),
            (reseal(operations=[]), "evidence_operation_missing"),
            (reseal(container_id=None, cleanup_outcome="never_created"), "evidence_container_inconsistent"),
        ]
        for change, code in cases:
            self.forged(task_id, change, code)

        def unknown_claim(evidence):
            operations = [dict(item) for item in evidence["operations"]]
            operations[0]["claim_id"] = "6" * 32
            return seal_evidence({**evidence, "operations": operations})

        self.forged(task_id, unknown_claim, "evidence_operation_unknown")

        def unsettled(evidence):
            operations = [{**item, "state": "uncertain"} for item in evidence["operations"]]
            return seal_evidence({**evidence, "operations": operations})

        self.forged(task_id, unsettled, "allocation_removal_unproven")
        self.assertEqual(self.slot_holder(), task_id)

    def test_revoked_acknowledged_start_cannot_be_reported_as_never_created(self):
        self.adapter.operation_timeout = 0.2
        task_id = self.uncertain(faults={"start": "hang_after_start"})
        # Revocation rewrites an acknowledged running claim to "revoked"; the acknowledgement stays.
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE broker_claims SET state = 'revoked' WHERE task_id = ? AND state IN ('running', 'uncertain')",
                (task_id,),
            )
        self.assertIn("revoked", self.claim_states(task_id))
        never_created = {"container_id": None, "cleanup_outcome": "never_created"}
        self.forged(task_id, lambda evidence: seal_evidence({**evidence, **never_created, "operations": []}),
                    "evidence_operation_missing")
        self.forged(task_id, lambda evidence: seal_evidence({
            **evidence, **never_created,
            "operations": [item for item in evidence["operations"] if item["kind"] != "start"],
        }), "evidence_operation_missing")

    def test_wrong_peer_identity_is_refused(self):
        task_id = self.uncertain()
        self.broker.identity = "7" * 64
        self.assert_retained(task_id, self.request(task_id), "broker_identity_mismatch")

    def test_replayed_evidence_and_container_substitution_are_refused(self):
        task_id = self.uncertain()
        self.broker.reconcile_fault = "stop_only"
        first = self.request(task_id)
        self.assertIsNotNone(first["evidence_id"])
        self.broker.reconcile_fault = None
        container = self.broker.tasks[task_id]["container_id"]
        # A different container ID is never accepted for the same recorded allocation.
        self.forged(task_id, lambda evidence: seal_evidence({**evidence, "container_id": "8" * 64}),
                    "evidence_container_inconsistent")
        # Re-presenting an already received evidence identifier is a replay.
        self.forged(task_id, lambda evidence: seal_evidence({**evidence, "evidence_id": first["evidence_id"]}),
                    "reconciliation_evidence_replayed")
        self.assertEqual(self.broker.tasks[task_id]["container_id"], container)

    def test_cross_task_evidence_cannot_release_another_task(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"])
        # Evidence belongs to exactly one task: it cannot be decided under a different task.
        self.decide(task_id, removed["evidence_id"])
        second = self.uncertain("second-key-0001")
        with self.assertRaises(DistributedError) as refused:
            self.decide(second, removed["evidence_id"], key="cross-task-key-001")
        self.assertEqual(refused.exception.code, "evidence_not_found")
        self.assertEqual(self.slot_holder(), second)

    def test_core_signs_only_its_own_requests(self):
        task_id = self.uncertain()
        authorization = self.service.inspect(task_id)["authorization"]
        request = ReconciliationRequest(
            schema_version=1, request_id="9" * 32, task_id=task_id,
            allocation_id=authorization["allocation_id"], mode="remove", lease_generation=50,
            snapshot_digest=authorization["snapshot_digest"], image_digest=authorization["image_digest"],
            resource_profile=authorization["resource_profile"], issuer="synai-core:" + "0" * 32,
            audience=f"synai-broker-reconcile:{authorization['allocation_id']}",
            issued_at=int(time.time()), deadline=int(time.time()) + 30,
        )
        with self.assertRaises(ValueError):
            self.authority.sign_reconciliation_request(request)


class DecisionTests(ReconciliationHarness):
    def test_repeated_decisions_are_idempotent_and_cannot_force_release(self):
        task_id = self.uncertain()
        inspected = self.request(task_id, mode="inspect")
        for decision_key in ("force-key-000001", "force-key-000002"):
            with self.assertRaises(DistributedError) as forced:
                self.decide(task_id, inspected["evidence_id"], key=decision_key)
            self.assertEqual(forced.exception.code, "reconciliation_evidence_insufficient")
        retained = self.decide(task_id, inspected["evidence_id"], decision="retain", key="retain-key-00001")
        self.assertEqual((retained["state"], retained["released"]), ("uncertain", False))
        self.assertTrue(self.decide(task_id, inspected["evidence_id"], "retain", "retain-key-00001")["idempotent"])
        with self.assertRaises(DistributedError) as conflict:
            self.decide(task_id, inspected["evidence_id"], decision="release", key="retain-key-00001")
        self.assertEqual(conflict.exception.code, "idempotency_conflict")
        self.assertEqual(self.slot_holder(), task_id)

        removed = self.request(task_id)
        first = self.decide(task_id, removed["evidence_id"], key="release-key-0001")
        again = self.decide(task_id, removed["evidence_id"], key="release-key-0001")
        self.assertEqual((first["idempotent"], again["idempotent"]), (False, True))
        self.assertEqual({**first, "idempotent": True}, again)
        with self.assertRaises(DistributedError) as repeated:
            self.decide(task_id, removed["evidence_id"], key="release-key-0002")
        self.assertEqual(repeated.exception.code, "task_not_uncertain")
        with self.assertRaises(DistributedError) as closed:
            self.request(task_id)
        self.assertEqual(closed.exception.code, "task_not_uncertain")
        audit = self.service.inspect(task_id)["audit"]
        refusals = [item for item in audit if item["detail"].get("refusal_code")]
        self.assertGreaterEqual(len(refusals), 3)

    def test_superseded_and_expired_evidence_cannot_release(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        self.request(task_id, mode="inspect")
        with self.assertRaises(DistributedError) as superseded:
            self.decide(task_id, removed["evidence_id"])
        self.assertEqual(superseded.exception.code, "reconciliation_evidence_superseded")
        fresh = self.request(task_id)
        self.assertTrue(fresh["releasable"], fresh)
        self.offset = task_reconciliation.DECISION_WINDOW_SECONDS + 1
        with self.assertRaises(DistributedError) as expired:
            self.decide(task_id, fresh["evidence_id"], key="expired-key-0001")
        self.assertEqual(expired.exception.code, "reconciliation_evidence_expired")
        self.assertEqual(self.slot_holder(), task_id)

    def test_preconditions_bind_the_exact_uncertain_task(self):
        task_id = self.uncertain()
        with self.assertRaises(DistributedError) as mismatch:
            self.request(task_id, confirm="0" * 32)
        self.assertEqual(mismatch.exception.code, "reconciliation_confirmation_mismatch")
        pending = self.create("pending-key-0001")
        with self.assertRaises(DistributedError) as not_uncertain:
            self.request(pending)
        self.assertEqual(not_uncertain.exception.code, "task_not_uncertain")
        self.sql("UPDATE production_tasks SET owner_expires_at = ? WHERE task_id = ?", (int(time.time()) + 60, task_id))
        with self.assertRaises(DistributedError) as owned:
            self.request(task_id)
        self.assertEqual(owned.exception.code, "task_owner_conflict")
        self.assertEqual(self.broker.reconcile_requests, [])

    def test_core_crash_during_reconciliation_resumes_without_release(self):
        task_id = self.uncertain()
        # Crash after the write-ahead record, before anything is sent.
        self.service._write_ahead(task_id, "remove", "a" * 64)
        with self.assertRaises(DistributedError) as busy:
            self.request(task_id)
        self.assertEqual(busy.exception.code, "reconciliation_in_progress")
        self.assertIn("reconciliation_request_unanswered", self.service.inspect(task_id)["remaining_uncertainty"])
        self.offset = task_reconciliation.REQUEST_LIFETIME_SECONDS + 1
        # Crash after the Broker removed the allocation but before Core recorded the evidence.
        restarted = TaskReconciliationService(
            self.tasks, self.authority, self.broker, broker_identity=BROKER_IDENTITY,
            clock=lambda: time.time() + self.offset,
        )
        with mock.patch.object(restarted, "_record_evidence", side_effect=KeyboardInterrupt("core stopped")):
            with self.assertRaises(KeyboardInterrupt):
                self.run_async(restarted.request_evidence(
                    task_id, mode="remove", principal_token_hash=self.web_principal, confirm_task_id=task_id,
                ))
        self.assertFalse(self.broker.tasks[task_id]["container"])
        self.assertEqual(self.slot_holder(), task_id)
        self.assertEqual(self.tasks.task(task_id)["state"], "uncertain")
        self.offset = 2 * (task_reconciliation.REQUEST_LIFETIME_SECONDS + 1)
        recovered = self.request(task_id)
        self.assertEqual((recovered["releasable"], recovered["cleanup_outcome"]), (True, "removed"))
        generations = [item["lease_generation"] for item in self.service.inspect(task_id)["requests"]]
        self.assertEqual(generations, sorted(set(generations)))
        self.decide(task_id, recovered["evidence_id"])
        self.assertIsNone(self.slot_holder())


class OperatorRouteTests(ReconciliationHarness):
    def setUp(self) -> None:
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(
            WebConfig(Path(self.temp.name) / "data", (), initial_password=PASSWORD), provider=_Provider(),
        )
        self.context = TestClient(self.app)
        self.client = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        login = self.client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        self.assertEqual(login.status_code, 200)
        self.headers = {"Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]}

    def path(self, task_id, suffix=""):
        return f"/api/v1/operator/production-tasks/{task_id}/reconciliation{suffix}"

    def test_routes_are_disabled_until_explicitly_wired(self):
        task_id = "a" * 32
        self.assertIsNone(self.app.state.services.task_reconciliation)
        response = self.client.get(self.path(task_id))
        self.assertEqual((response.status_code, response.json()["error"]["code"]),
                         (503, "production_reconciliation_unavailable"))

    def test_operator_workflow_requires_authentication_csrf_and_exact_confirmation(self):
        self.app.state.services.task_reconciliation = self.service
        task_id = self.uncertain()
        body = {"confirm_task_id": task_id, "mode": "remove"}
        anonymous = TestClient(self.app)
        self.assertEqual(anonymous.get(self.path(task_id)).status_code, 401)
        self.assertEqual(anonymous.post(self.path(task_id, "/evidence"), json=body,
                                        headers={"Origin": ORIGIN}).status_code, 401)
        no_csrf = self.client.post(self.path(task_id, "/evidence"), json=body, headers={"Origin": ORIGIN})
        self.assertEqual(no_csrf.status_code, 403)
        wrong_origin = self.client.post(self.path(task_id, "/evidence"), json=body,
                                        headers={**self.headers, "Origin": "http://evil.example"})
        self.assertEqual(wrong_origin.status_code, 403)
        for invalid in ({**body, "mode": "shell"}, {**body, "container": "x"}, {"mode": "remove"}):
            response = self.client.post(self.path(task_id, "/evidence"), json=invalid, headers=self.headers)
            self.assertEqual(response.status_code, 422, invalid)
        mismatch = self.client.post(self.path(task_id, "/evidence"),
                                    json={**body, "confirm_task_id": "0" * 32}, headers=self.headers)
        self.assertEqual(mismatch.status_code, 422)
        self.assertEqual(self.broker.reconcile_requests, [])

        view = self.client.get(self.path(task_id))
        self.assertEqual(view.status_code, 200)
        self.assertIn("allocation_removal_unproven", view.json()["remaining_uncertainty"])
        inspected = self.client.post(self.path(task_id, "/evidence"),
                                     json={**body, "mode": "inspect"}, headers=self.headers).json()
        decision = {"confirm_task_id": task_id, "evidence_id": inspected["evidence_id"],
                    "decision": "release", "idempotency_key": "route-key-000001"}
        forced = self.client.post(self.path(task_id, "/decision"), json=decision, headers=self.headers)
        self.assertEqual((forced.status_code, forced.json()["error"]["code"]),
                         (409, "reconciliation_evidence_insufficient"))
        self.assertEqual(self.slot_holder(), task_id)
        removed = self.client.post(self.path(task_id, "/evidence"), json=body, headers=self.headers).json()
        self.assertTrue(removed["releasable"], removed)
        unsigned = self.client.post(self.path(task_id, "/decision"),
                                    json={**decision, "evidence_id": removed["evidence_id"]},
                                    headers={"Origin": ORIGIN})
        self.assertEqual(unsigned.status_code, 403)
        released = self.client.post(self.path(task_id, "/decision"),
                                    json={**decision, "evidence_id": removed["evidence_id"],
                                          "idempotency_key": "route-key-000002"}, headers=self.headers)
        self.assertEqual(released.status_code, 200, released.text)
        self.assertTrue(released.json()["released"])
        self.assertIsNone(self.slot_holder())

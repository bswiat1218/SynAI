"""Phase 13F-D Core reconciliation of uncertain production tasks from Broker evidence.

Execution and reconciliation use the deterministic ``tests.broker_double.FakeBroker``; no
container, Podman runtime or host resource is touched. These tests are protocol evidence
for Core's evidence verification and slot retention, not real-host cleanup evidence.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from synai.broker.protocol import canonical_json
from synai.broker.reconciliation import ReconciliationRequest, seal_evidence
from synai.web import task_reconciliation
from synai.web.app import create_app
from synai.web.broker_adapter import BrokerTransportRejected, DisabledBrokerTransport
from synai.web.broker_control import BrokerControlConfig, create_broker_control_app
from synai.web.config import WebConfig
from synai.web.distributed import DistributedError
from synai.web.task_authority import (
    MAX_CHECKPOINT_BYTES,
    MAX_GOAL_CHARACTERS,
    MAX_PLAN_BYTES,
    MAX_RESULT_BYTES,
    MAX_ROUTE_BYTES,
    principal_digest,
)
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
            allow_removal=True, clock=lambda: time.time() + self.offset,
        )
        self.addCleanup(self.service.close)

    def uncertain(self, key="create-key-0001", faults=None):
        self.broker.faults = faults or {"verify": "drop_reply"}
        task_id, _ = self.approved(key)
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.slot_holder(), task_id)
        self.broker.faults = {}
        return task_id

    def request(self, task_id, mode="remove", confirm=None):
        return self.run_async(self.service.request_evidence(
            task_id, project_id=self.project_id, mode=mode,
            principal_token_hash=self.web_principal, confirm_task_id=confirm or task_id,
        ))

    def inspect(self, task_id, service=None):
        return (service or self.service).inspect(
            task_id, project_id=self.project_id, principal_token_hash=self.web_principal,
        )

    def decide(self, task_id, evidence_id, decision="release", key="decision-key-00001"):
        return self.service.decide(
            task_id, project_id=self.project_id, evidence_id=evidence_id, decision=decision, idempotency_key=key,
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
        view = self.inspect(task_id)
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
        view = self.inspect(task_id)
        self.assertEqual(view["releasable_evidence_id"], removed["evidence_id"])
        outcome = self.decide(task_id, removed["evidence_id"])
        self.assertEqual((outcome["state"], outcome["released"]), ("failed", True))
        self.assertIsNone(self.slot_holder())
        task = self.tasks.task(task_id)
        self.assertEqual(task["state"], "failed")
        self.assertEqual(self.inspect(task_id)["unresolved_operations"], [])
        self.assertFalse({"issued", "running", "uncertain"} & set(self.claim_states(task_id)))
        actions = [item["action"] for item in self.inspect(task_id)["audit"]]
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
        for index, faults in enumerate(({"start": "hang"}, {"start": "drop_reply"})):
            self.setUp()
            self.adapter.operation_timeout = 0.2
            task_id = self.uncertain(f"loss-key-{index:05d}", faults)
            removed = self.request(task_id)
            self.assertTrue(removed["releasable"], (faults, removed))
            expected = "never_created" if faults["start"] == "hang" else "removed"
            self.assertEqual(removed["cleanup_outcome"], expected, faults)
            self.decide(task_id, removed["evidence_id"])
            self.assertIsNone(self.slot_holder())

    def test_uncertain_broker_worker_refuses_inspection_and_cleanup(self):
        self.adapter.operation_timeout = 0.2
        task_id = self.uncertain(faults={"start": "hang_after_start"})
        for mode in ("inspect", "remove"):
            outcome = self.request(task_id, mode=mode)
            code = "inspection_only" if mode == "inspect" else "worker_custody_unresolved"
            self.assert_retained(task_id, outcome, code)
        self.assertNotEqual(self.broker.tasks[task_id]["state"], "removed")
        self.assertIn("uncertain", {item["state"] for item in self.broker.operations[task_id].values()})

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
    def test_evidence_arriving_after_request_deadline_cannot_release(self):
        task_id = self.uncertain()
        reconcile = self.broker.reconcile

        async def late_reply(request, signature):
            reply = await reconcile(request, signature)
            self.offset += 61
            return reply

        self.broker.reconcile = late_reply
        outcome = self.request(task_id)
        self.assert_retained(task_id, outcome, "evidence_stale")

    def test_pending_request_requires_bounded_canonical_authority_before_new_dispatch(self):
        task_id = self.uncertain()
        pending = self.request(task_id, mode="inspect")
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT request_json FROM production_reconciliation_requests WHERE request_id = ?",
                (pending["request_id"],),
            ).fetchone()
            malformed = row["request_json"][:-1] + ',"deadline":0}'
            connection.execute(
                "UPDATE production_reconciliation_requests SET request_json = ?, state = 'sent' WHERE request_id = ?",
                (malformed, pending["request_id"]),
            )
        dispatched = len(self.broker.reconcile_requests)
        with self.assertRaises(DistributedError) as refused:
            self.request(task_id)
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(len(self.broker.reconcile_requests), dispatched)
        self.assertEqual(self.slot_holder(), task_id)
        for size in (task_reconciliation.MAX_EVIDENCE_BYTES + 1,
                     task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT + 1):
            with self.subTest(size=size), self.database.connect() as connection:
                connection.execute(
                    "UPDATE production_reconciliation_requests SET request_json = ? WHERE request_id = ?",
                    ("x" * size, pending["request_id"]),
                )
                with self.assertRaises(DistributedError) as too_large:
                    self.request(task_id)
                self.assertEqual(too_large.exception.code, "reconciliation_history_invalid")
                self.assertEqual(len(self.broker.reconcile_requests), dispatched)
                self.assertEqual(self.slot_holder(), task_id)

    def test_worker_custody_blocks_reported_release_even_with_removal_evidence(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"])
        self.sql("UPDATE production_tasks SET failure_code = ? WHERE task_id = ?", ("worker_cleanup_unresolved", task_id))
        view = self.inspect(task_id)
        self.assertIn("worker_cleanup_unresolved", view["remaining_uncertainty"])
        self.assertIsNone(view["releasable_evidence_id"])
        self.assertFalse(view["evidence"][-1]["releasable"])
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"])
        self.assertEqual(refused.exception.code, "worker_cleanup_unresolved")
        self.assertEqual(self.slot_holder(), task_id)

    def test_worker_custody_prevents_new_evidence_from_claiming_release(self):
        task_id = self.uncertain()
        self.sql("UPDATE production_tasks SET failure_code = ? WHERE task_id = ?", ("restart_execution_unresolved", task_id))
        removed = self.request(task_id)
        self.assertFalse(removed["releasable"])
        self.assertEqual(removed["error_code"], "worker_cleanup_unresolved")
        self.assertIsNone(self.inspect(task_id)["releasable_evidence_id"])
        self.assertEqual(self.slot_holder(), task_id)

    def test_live_owner_makes_previously_valid_evidence_unreleasable(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"])
        self.sql("UPDATE production_tasks SET owner_expires_at = ? WHERE task_id = ?", (int(time.time()) + 60, task_id))
        view = self.inspect(task_id)
        self.assertIsNone(view["releasable_evidence_id"])
        self.assertFalse(view["evidence"][-1]["releasable"])
        self.assertIn("task_owner_conflict", view["remaining_uncertainty"])
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"])
        self.assertEqual(refused.exception.code, "task_owner_conflict")
        self.assertEqual(self.slot_holder(), task_id)

    def test_expiry_is_checked_after_acquiring_the_decision_transaction(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        decision = self.service._decision_locked

        def delayed_decision(*args, **kwargs):
            self.offset = task_reconciliation.DECISION_WINDOW_SECONDS + 1
            return decision(*args, **kwargs)

        with mock.patch.object(self.service, "_decision_locked", side_effect=delayed_decision):
            with self.assertRaises(DistributedError) as refused:
                self.decide(task_id, removed["evidence_id"])
        self.assertEqual(refused.exception.code, "reconciliation_evidence_expired")
        self.assertEqual(self.slot_holder(), task_id)

    def test_decision_rechecks_expiry_after_a_real_sqlite_lock_wait(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        connect = self.database.connect
        begin_attempted = threading.Event()
        finished = threading.Event()
        outcome: list[object] = []

        @contextlib.contextmanager
        def observable_connection(**kwargs):
            with connect(**kwargs) as connection:
                connection.set_trace_callback(
                    lambda statement: begin_attempted.set() if statement == "BEGIN IMMEDIATE" else None,
                )
                yield connection

        def decide():
            try:
                outcome.append(self.decide(task_id, removed["evidence_id"]))
            except DistributedError as exc:
                outcome.append(exc)
            finally:
                finished.set()

        with self.database.connect() as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            with mock.patch.object(self.database, "connect", side_effect=observable_connection):
                worker = threading.Thread(target=decide)
                worker.start()
                try:
                    self.assertTrue(begin_attempted.wait(5))
                    self.assertFalse(finished.is_set())
                    self.offset = task_reconciliation.DECISION_WINDOW_SECONDS + 1
                finally:
                    blocker.commit()
                    worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(outcome), 1)
        self.assertIsInstance(outcome[0], DistributedError)
        self.assertEqual(outcome[0].code, "reconciliation_evidence_expired")
        self.assertEqual(self.slot_holder(), task_id)

    def test_evidence_age_is_checked_after_acquiring_the_recording_transaction(self):
        task_id = self.uncertain()
        transaction = self.tasks.transaction
        entered = 0

        @contextlib.contextmanager
        def delayed_recording():
            nonlocal entered
            with transaction() as connection:
                entered += 1
                if entered == 2:
                    self.offset = task_reconciliation.MAX_EVIDENCE_AGE_SECONDS + 1
                yield connection

        with mock.patch.object(self.tasks, "transaction", side_effect=delayed_recording):
            outcome = self.request(task_id)
        self.assertFalse(outcome["releasable"])
        self.assertEqual(outcome["error_code"], "evidence_stale")
        self.assertEqual(self.slot_holder(), task_id)

    def test_evidence_age_is_rechecked_after_conflict_validation(self):
        task_id = self.uncertain()
        conflict = self.service._record_conflict

        def expire_during_conflict(*args):
            result = conflict(*args)
            self.offset = task_reconciliation.MAX_EVIDENCE_AGE_SECONDS + 1
            return result

        with mock.patch.object(self.service, "_record_conflict", side_effect=expire_during_conflict):
            outcome = self.request(task_id)
        self.assertFalse(outcome["releasable"])
        self.assertEqual(outcome["error_code"], "evidence_stale")
        self.assertEqual(self.slot_holder(), task_id)

    def test_expiry_is_rechecked_after_evidence_validation(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        validate = self.service._release_refusal

        def expire_during_validation(*args, **kwargs):
            result = validate(*args, **kwargs)
            self.offset = task_reconciliation.DECISION_WINDOW_SECONDS + 1
            return result

        with mock.patch.object(self.service, "_release_refusal", side_effect=expire_during_validation):
            with self.assertRaises(DistributedError) as refused:
                self.decide(task_id, removed["evidence_id"])
        self.assertEqual(refused.exception.code, "reconciliation_evidence_expired")
        self.assertEqual(self.slot_holder(), task_id)

    def test_inspection_bounds_history_and_does_not_claim_eligibility_when_truncated(self):
        task_id = self.uncertain()
        self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"])
        with mock.patch.object(task_reconciliation, "MAX_HISTORY_ROWS", 1):
            view = self.inspect(task_id)
        self.assertEqual(len(view["requests"]), 1)
        self.assertEqual(len(view["evidence"]), 1)
        self.assertTrue(view["history_truncated"]["requests"])
        self.assertTrue(view["history_truncated"]["evidence"])
        self.assertIn("reconciliation_history_exceeds_inspection_limit", view["remaining_uncertainty"])
        self.assertIsNone(view["releasable_evidence_id"])
        self.assertEqual(self.slot_holder(), task_id)

    def test_inspection_rejects_an_oversized_operation_journal(self):
        task_id = self.uncertain()
        with self.database.connect() as connection:
            connection.executemany(
                "INSERT INTO production_task_operations(operation_id, task_id, sequence, kind, arguments_digest, "
                "owner_generation, state, created_at, updated_at) VALUES (?, ?, ?, 'status', ?, 1, 'failed', 1, 1)",
                ((f"{number:032x}", task_id, 1000 + number, "a" * 64)
                 for number in range(task_reconciliation.MAX_OPERATIONS_PER_TASK + 1)),
            )
        with self.assertRaises(DistributedError) as refused:
            self.inspect(task_id)
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")

    def test_inspection_rejects_oversized_operation_claim_binding(self):
        task_id = self.uncertain()
        self.sql(
            "UPDATE production_task_operations SET claim_id = ? WHERE task_id = ? AND sequence = 1",
            ("x" * (1024 * 1024), task_id),
        )
        with self.assertRaises(DistributedError) as refused:
            self.inspect(task_id)
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(self.slot_holder(), task_id)

    def test_retain_rejects_oversized_evidence_before_materialization(self):
        task_id = self.uncertain()
        evidence = self.request(task_id, mode="inspect")
        self.sql(
            "UPDATE production_reconciliation_evidence SET evidence_json = ? WHERE evidence_id = ?",
            ("x" * (task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT + 1), evidence["evidence_id"]),
        )
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, evidence["evidence_id"], decision="retain", key="oversized-retain-key")
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(self.slot_holder(), task_id)
        self.assertEqual(self.slot_holder(), task_id)

    def test_inspection_rejects_uncanonical_or_oversized_audit_details(self):
        task_id = self.uncertain()
        self.request(task_id, mode="inspect")
        for raw in ('{"value":1,"value":2}', "x" * (task_reconciliation.MAX_AUDIT_DETAIL_BYTES + 1)):
            with self.subTest(size=len(raw)), self.database.connect() as connection:
                connection.execute("UPDATE production_reconciliation_audit SET detail_json = ? WHERE task_id = ?",
                                   (raw, task_id))
                with self.assertRaises(DistributedError) as refused:
                    self.inspect(task_id)
                self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
                self.assertEqual(self.slot_holder(), task_id)

    def test_pending_request_index_upgrade_preserves_existing_history(self):
        task_id = self.uncertain()
        request = self.request(task_id, mode="inspect")
        with self.database.connect() as connection:
            connection.execute("DROP INDEX IF EXISTS production_reconciliation_pending")
            connection.execute("PRAGMA user_version = 17")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT request_id FROM production_reconciliation_requests WHERE task_id = ?", (task_id,),
            ).fetchone()["request_id"], request["request_id"])
            plan = [row["detail"] for row in connection.execute(
                "EXPLAIN QUERY PLAN SELECT request_json FROM production_reconciliation_requests "
                "WHERE task_id = ? AND state = 'sent' ORDER BY lease_generation DESC LIMIT 1", (task_id,),
            )]
        self.assertTrue(any("production_reconciliation_pending" in item for item in plan), plan)
        self.assertFalse(any("TEMP B-TREE" in item for item in plan), plan)

    def test_pre_admission_unresolved_worker_is_visible_in_inspection(self):
        task_id = self.create()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        self.tasks.mark_pre_admission_worker_unresolved(owner)
        view = self.inspect(task_id)
        self.assertEqual(view["state"], "created")
        self.assertIn("worker_cleanup_unresolved", view["remaining_uncertainty"])
        self.assertIsNone(view["releasable_evidence_id"])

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
                task_id, project_id=self.project_id, mode="remove",
                principal_token_hash=self.web_principal, confirm_task_id=task_id,
            ))
            await asyncio.sleep(0.05)
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending

        self.run_async(cancel())
        requests = self.inspect(task_id)["requests"]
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
            allow_removal=True,
        )
        for mode in ("inspect", "remove"):
            with self.assertRaises(DistributedError) as refused:
                self.run_async(disabled.request_evidence(
                    task_id, project_id=self.project_id, mode=mode,
                    principal_token_hash=self.web_principal, confirm_task_id=task_id,
                ))
            self.assertEqual((refused.exception.code, refused.exception.status_code),
                             ("production_broker_not_qualified", 503))
        self.assertEqual(self.inspect(task_id, disabled)["requests"], [])
        self.assertEqual(self.slot_holder(), task_id)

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

    def test_pending_history_does_not_make_stale_broker_evidence_fresh(self):
        task_id = self.uncertain()

        def delayed(*_args):
            self.offset += 121
            return task_reconciliation._HISTORY_PENDING

        with mock.patch.object(self.service, "_record_conflict", side_effect=delayed):
            outcome = self.request(task_id)
        self.assert_retained(task_id, outcome, "evidence_stale")

    def test_release_rechecks_observation_against_stored_receipt(self):
        task_id = self.uncertain()
        outcome = self.request(task_id)
        self.assertTrue(outcome["releasable"])
        self.offset += 121
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_reconciliation_evidence SET received_at = ? WHERE evidence_id = ?",
                (int(time.time() + self.offset), outcome["evidence_id"]),
            )
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, outcome["evidence_id"])
        self.assertEqual(refused.exception.code, "evidence_stale")
        self.assertEqual(self.slot_holder(), task_id)

    def test_duplicate_claim_and_wrong_kind_are_not_valid_operation_evidence(self):
        task_id = self.uncertain()

        def duplicate_claim(evidence):
            operations = [dict(item) for item in evidence["operations"]]
            duplicate = {**operations[0], "operation_id": "f" * 32}
            return seal_evidence({**evidence, "operations": [duplicate, *operations]})

        self.forged(task_id, duplicate_claim, "evidence_operation_unknown")

        def wrong_kind(evidence):
            operations = [dict(item) for item in evidence["operations"]]
            operations[0]["kind"] = "injected"
            return seal_evidence({**evidence, "operations": operations})

        self.forged(task_id, wrong_kind, "evidence_operation_unknown")

    def test_effectful_core_operation_without_claim_blocks_reconciliation(self):
        task_id = self.uncertain()
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO production_task_operations(operation_id, task_id, sequence, kind, arguments_digest, "
                "owner_generation, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("f" * 32, task_id, 999, "start", "a" * 64, 1, "uncertain", 1, 1),
            )
        outcome = self.request(task_id)
        self.assert_retained(task_id, outcome, "operation_claim_mismatch")

    def test_nonpositive_evidence_rowid_is_validated_before_release(self):
        task_id = self.uncertain()
        previous = self.request(task_id, mode="inspect")
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                (previous["evidence_id"],),
            ).fetchone()
            old = seal_evidence({**json.loads(row[0]), "container_id": "8" * 64})
            connection.execute(
                "UPDATE production_reconciliation_evidence SET rowid = ?, evidence_json = ?, evidence_digest = ? "
                "WHERE evidence_id = ?",
                (-(2**63), canonical_json(old).decode(), old["evidence_digest"], previous["evidence_id"]),
            )
        outcome = self.request(task_id)
        self.assert_retained(task_id, outcome, "evidence_container_inconsistent")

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
        never_created = {
            "container_id": None, "cleanup_outcome": "never_created", "observed_state": "verified_absent",
            "ownership_verified": True, "slot_state": "released", "task_state": "removed", "error_code": None,
        }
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

    def test_large_history_is_validated_in_bounded_resumable_batches_before_release(self):
        task_id = self.uncertain()
        for _ in range(40):
            self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        self.assertEqual((removed["releasable"], removed["error_code"]),
                         (False, "reconciliation_history_validation_pending"))
        batch = self.service._history_batch
        evidence = self.service._history_evidence
        request = self.service._history_request
        counts = []
        with mock.patch.object(self.service, "_history_evidence", wraps=evidence) as evidence_calls, \
                mock.patch.object(self.service, "_history_request", wraps=request) as request_calls:
            def observed(*args):
                before = evidence_calls.call_count + request_calls.call_count
                result = batch(*args)
                counts.append(evidence_calls.call_count + request_calls.call_count - before)
                return result
            with mock.patch.object(self.service, "_history_batch", side_effect=observed):
                for attempt in range(10):
                    try:
                        outcome = self.decide(task_id, removed["evidence_id"], key="bounded-history-key")
                        break
                    except DistributedError as exc:
                        self.assertEqual(exc.code, "reconciliation_history_validation_pending")
                        self.assertEqual(self.slot_holder(), task_id)
                else:
                    self.fail("Complete history did not finish in bounded batches")
        self.assertEqual(attempt, 2)
        self.assertTrue(outcome["released"])
        self.assertIsNone(self.slot_holder())
        self.assertTrue(counts)
        self.assertLessEqual(max(counts), task_reconciliation.HISTORY_BATCH_ROWS)
        self.assertGreater(sum(counts), 2 * task_reconciliation.HISTORY_BATCH_ROWS)

    def test_oversized_sqlite_history_cannot_exceed_engine_length_bound(self):
        task_id = self.uncertain()
        inspected = self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_reconciliation_evidence SET evidence_json = ? WHERE evidence_id = ?",
                ("x" * (task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT + 1), inspected["evidence_id"]),
            )
        observed_limits = []
        batch = self.service._history_batch

        def observe(scan, *args):
            observed_limits.append(scan.connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH))
            return batch(scan, *args)

        with mock.patch.object(self.service, "_history_batch", side_effect=observe):
            with self.assertRaises(DistributedError) as refused:
                self.decide(task_id, removed["evidence_id"], key="oversized-sqlite-history")
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(observed_limits, [task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT])
        self.assertEqual(self.slot_holder(), task_id)

    def test_release_accepts_preexisting_valid_multibyte_task_result(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        result = canonical_json({"summary": "\U0001f600" * 1_100_000}).decode("utf-8")
        self.assertGreater(len(result.encode("utf-8")), 4 * 1024 * 1024)
        with self.database.connect() as connection:
            connection.execute("UPDATE production_tasks SET result_json = ? WHERE task_id = ?", (result, task_id))
        outcome = self.decide(task_id, removed["evidence_id"], key="multibyte-prior-result")
        self.assertTrue(outcome["released"])
        self.assertIsNone(self.slot_holder())

    def test_sqlite_limit_allows_the_maximum_legacy_multibyte_task_fields_together(self):
        task_id = self.uncertain()

        def legacy_json(limit):
            value = canonical_json({"x": "\U0001f600" * (limit - 8)}).decode("utf-8")
            self.assertLessEqual(len(value), limit)
            return value

        result = legacy_json(MAX_RESULT_BYTES)
        checkpoint = legacy_json(MAX_CHECKPOINT_BYTES)
        plan = legacy_json(MAX_PLAN_BYTES)
        route = legacy_json(MAX_ROUTE_BYTES)
        model = "\U0001f600" * (MAX_ROUTE_BYTES - 100)
        goal = "\U0001f600" * MAX_GOAL_CHARACTERS
        message = "\U0001f600" * 1024
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_tasks SET result_json = ?, checkpoint_json = ?, plan_json = ?, route_json = ?, "
                "selected_model = ?, goal = ?, failure_message = ? WHERE task_id = ?",
                (result, checkpoint, plan, route, model, goal, message, task_id),
            )
            size = sum(len(value.encode("utf-8")) for value in (result, checkpoint, plan, route, model, goal, message))
            self.assertGreater(size, 11 * 1024 * 1024)
            self.assertLess(size, task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT)
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT)
            row = self.tasks._task(connection, task_id)
            self.assertEqual(row["result_json"], result)
            self.assertEqual(row["checkpoint_json"], checkpoint)

    def test_evidence_recording_also_bounds_sqlite_history_materialization(self):
        task_id = self.uncertain()
        inspected = self.request(task_id, mode="inspect")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_reconciliation_evidence SET evidence_json = ? WHERE evidence_id = ?",
                ("x" * (task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT + 1), inspected["evidence_id"]),
            )
        observed_limits = []
        batch = self.service._history_batch

        def observe(scan, *args):
            observed_limits.append(scan.connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH))
            return batch(scan, *args)

        with mock.patch.object(self.service, "_history_batch", side_effect=observe):
            removed = self.request(task_id)
        self.assertEqual((removed["releasable"], removed["error_code"]),
                         (False, "reconciliation_history_invalid"))
        self.assertEqual(observed_limits, [task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT])
        self.assertEqual(self.slot_holder(), task_id)

    def test_history_recording_preserves_a_lower_existing_sqlite_limit(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        batch = self.service._history_batch
        observed_limits = []

        def observe(scan, *args):
            observed_limits.append(scan.connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH))
            return batch(scan, *args)

        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                (removed["evidence_id"],),
            ).fetchone()
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
            with mock.patch.object(self.service, "_history_batch", side_effect=observe):
                self.assertIsNone(self.service._record_conflict(connection, task_id, json.loads(row["evidence_json"])))
            self.assertEqual(connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH), 1024 * 1024)
        self.assertEqual(observed_limits, [1024 * 1024])
        self.assertEqual(self.slot_holder(), task_id)

    def test_oversized_current_evidence_fails_closed_before_history_scan(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_reconciliation_evidence SET evidence_json = ? WHERE evidence_id = ?",
                ("x" * (task_reconciliation.HISTORY_SQLITE_LENGTH_LIMIT + 1), removed["evidence_id"]),
            )
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"], key="oversized-current-evidence")
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(self.slot_holder(), task_id)
        self.assertEqual(self.service._history_scans, {})

    def test_history_and_claim_queries_use_bounded_indexes(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                (removed["evidence_id"],),
            ).fetchone()
            statements = []
            connection.set_trace_callback(statements.append)
            self.assertIsNone(self.service._record_conflict(connection, task_id, json.loads(row["evidence_json"])))
            connection.set_trace_callback(None)
            relevant = [
                statement for statement in statements
                if "FROM broker_claims c" in statement
                or "FROM production_task_operations o" in statement
                or "FROM production_reconciliation_evidence e" in statement
                or "FROM production_reconciliation_requests r" in statement
            ]
            self.assertEqual(len(relevant), 4)
            plans = [
                [row["detail"] for row in connection.execute("EXPLAIN QUERY PLAN " + statement)]
                for statement in relevant
            ]
            range_query = relevant[2].replace(" ORDER BY e.rowid", " AND e.rowid > 0 ORDER BY e.rowid")
            range_plan = [row["detail"] for row in connection.execute("EXPLAIN QUERY PLAN " + range_query)]
        claim_plan, operation_plan, evidence_plan, request_plan = plans
        self.assertTrue(any("SEARCH o USING INDEX" in detail and "operation_id=?" in detail
                            for detail in claim_plan), claim_plan)
        self.assertTrue(any("SEARCH o USING INDEX" in detail and "task_id=?" in detail
                            for detail in operation_plan), operation_plan)
        self.assertTrue(any("SEARCH c USING INDEX" in detail and "operation_id=?" in detail
                            for detail in operation_plan), operation_plan)
        self.assertTrue(any("production_reconciliation_evidence_task" in detail for detail in evidence_plan), evidence_plan)
        self.assertTrue(any("production_reconciliation_evidence_task" in detail and "rowid>?" in detail
                            for detail in range_plan), range_plan)
        self.assertTrue(any("SEARCH r USING INDEX" in detail and "lease_generation>?" in detail
                            for detail in request_plan), request_plan)
        self.assertFalse(any("USE TEMP B-TREE" in detail for plan in plans for detail in plan), plans)

    def test_missing_claim_operation_binding_refuses_release(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        with self.database.connect() as connection:
            cursor = connection.execute(
                "UPDATE production_task_operations SET claim_id = NULL WHERE operation_id = "
                "(SELECT operation_id FROM broker_claims WHERE task_id = ? LIMIT 1)",
                (task_id,),
            )
            self.assertEqual(cursor.rowcount, 1)
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"], key="missing-claim-binding")
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(self.slot_holder(), task_id)

    def test_history_scan_capacity_and_idle_expiry_preserve_the_slot(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        with mock.patch.object(task_reconciliation, "HISTORY_BATCH_ROWS", 1), \
                mock.patch.object(task_reconciliation.time, "monotonic", return_value=100):
            for index in range(task_reconciliation.MAX_HISTORY_SCANS):
                with self.assertRaises(DistributedError) as pending:
                    self.decide(task_id, removed["evidence_id"], key=f"history-scan-{index:04d}")
                self.assertEqual(pending.exception.code, "reconciliation_history_validation_pending")
            with self.assertRaises(DistributedError) as busy:
                self.decide(task_id, removed["evidence_id"], key="history-scan-overflow")
            self.assertEqual((busy.exception.code, busy.exception.status_code), ("reconciliation_history_busy", 503))
            self.assertEqual(len(self.service._history_scans), task_reconciliation.MAX_HISTORY_SCANS)
            self.assertEqual(self.slot_holder(), task_id)
        with mock.patch.object(task_reconciliation, "HISTORY_BATCH_ROWS", 1), \
                mock.patch.object(task_reconciliation.time, "monotonic",
                                  return_value=101 + task_reconciliation.HISTORY_SCAN_IDLE_SECONDS):
            with self.assertRaises(DistributedError) as pending:
                self.decide(task_id, removed["evidence_id"], key="history-scan-overflow")
            self.assertEqual(pending.exception.code, "reconciliation_history_validation_pending")
            self.assertEqual(len(self.service._history_scans), 1)
            self.assertEqual(self.slot_holder(), task_id)

    def test_history_change_between_batches_restarts_validation_before_release(self):
        task_id = self.uncertain()
        for _ in range(4):
            self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        with mock.patch.object(task_reconciliation, "HISTORY_BATCH_ROWS", 2):
            with self.assertRaises(DistributedError) as pending:
                self.decide(task_id, removed["evidence_id"], key="history-change-key")
            self.assertEqual(pending.exception.code, "reconciliation_history_validation_pending")
            with self.database.connect() as connection:
                previous = connection.execute(
                    "SELECT evidence_id, evidence_json FROM production_reconciliation_evidence "
                    "WHERE task_id = ? ORDER BY rowid LIMIT 1", (task_id,),
                ).fetchone()
                forged = seal_evidence({**json.loads(previous["evidence_json"]), "container_id": "8" * 64})
                connection.execute(
                    "UPDATE production_reconciliation_evidence SET evidence_json = ?, evidence_digest = ? "
                    "WHERE evidence_id = ?",
                    (canonical_json(forged).decode(), forged["evidence_digest"], previous["evidence_id"]),
                )
            with self.assertRaises(DistributedError) as refused:
                self.decide(task_id, removed["evidence_id"], key="history-change-key")
            self.assertEqual(refused.exception.code, "evidence_container_inconsistent")
        self.assertEqual(self.slot_holder(), task_id)

    def test_history_change_after_last_batch_is_fenced_before_settlement(self):
        task_id = self.uncertain()
        inspected = self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        batch = self.service._history_batch
        changed = False

        def mutate_after_scan(*args):
            nonlocal changed
            result = batch(*args)
            if result is None and not changed:
                with self.database.connect() as connection:
                    row = connection.execute(
                        "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                        (inspected["evidence_id"],),
                    ).fetchone()
                    altered = seal_evidence({**json.loads(row["evidence_json"]), "container_id": "8" * 64})
                    connection.execute(
                        "UPDATE production_reconciliation_evidence SET evidence_json = ?, evidence_digest = ? "
                        "WHERE evidence_id = ?",
                        (canonical_json(altered).decode(), altered["evidence_digest"], inspected["evidence_id"]),
                    )
                changed = True
            return result

        with mock.patch.object(self.service, "_history_batch", side_effect=mutate_after_scan):
            with self.assertRaises(DistributedError) as pending:
                self.decide(task_id, removed["evidence_id"], key="history-final-race")
        self.assertEqual(pending.exception.code, "reconciliation_history_validation_pending")
        self.assertEqual(self.slot_holder(), task_id)
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"], key="history-final-race")
        self.assertEqual(refused.exception.code, "evidence_container_inconsistent")
        self.assertEqual(self.slot_holder(), task_id)

    def test_restarting_a_history_scan_does_not_repeat_broker_cleanup(self):
        task_id = self.uncertain()
        for _ in range(4):
            self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        calls = len(self.broker.reconcile_requests)
        with mock.patch.object(task_reconciliation, "HISTORY_BATCH_ROWS", 2):
            with self.assertRaises(DistributedError) as pending:
                self.decide(task_id, removed["evidence_id"], key="history-restart-key")
            self.assertEqual(pending.exception.code, "reconciliation_history_validation_pending")
            self.service.close()
            self.service = TaskReconciliationService(
                self.tasks, self.authority, self.broker, broker_identity=BROKER_IDENTITY,
                allow_removal=True, clock=lambda: time.time() + self.offset,
            )
            self.addCleanup(self.service.close)
            for _ in range(10):
                try:
                    outcome = self.decide(task_id, removed["evidence_id"], key="history-restart-key")
                    break
                except DistributedError as exc:
                    self.assertEqual(exc.code, "reconciliation_history_validation_pending")
                    self.assertEqual(self.slot_holder(), task_id)
            else:
                self.fail("History validation did not complete after restart")
        self.assertTrue(outcome["released"])
        self.assertEqual(len(self.broker.reconcile_requests), calls)

    def test_duplicate_json_keys_and_incomplete_history_fail_closed(self):
        for defect in ("duplicate", "missing"):
            with self.subTest(defect=defect):
                self.setUp()
                task_id = self.uncertain()
                inspected = self.request(task_id, mode="inspect")
                removed = self.request(task_id)
                with self.database.connect() as connection:
                    previous = connection.execute(
                        "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                        (inspected["evidence_id"],),
                    ).fetchone()
                    if defect == "missing":
                        connection.execute("DELETE FROM production_reconciliation_evidence WHERE evidence_id = ?",
                                           (inspected["evidence_id"],))
                    else:
                        earlier = json.loads(previous["evidence_json"])
                        original_container = earlier["container_id"]
                        changed = seal_evidence({**earlier, "container_id": "8" * 64})
                        raw = canonical_json(changed).decode().replace(
                            '"container_id":"' + "8" * 64 + '"',
                            '"container_id":"' + original_container + '","container_id":"' + "8" * 64 + '"',
                            1,
                        )
                        self.assertEqual(json.loads(raw)["container_id"], "8" * 64)
                        self.assertEqual(connection.execute("SELECT json_extract(?, '$.container_id')", (raw,)).fetchone()[0],
                                         original_container)
                        connection.execute(
                            "UPDATE production_reconciliation_evidence SET evidence_json = ?, evidence_digest = ? "
                            "WHERE evidence_id = ?",
                            (raw, changed["evidence_digest"], inspected["evidence_id"]),
                        )
                with self.assertRaises(DistributedError) as refused:
                    self.decide(task_id, removed["evidence_id"], key="invalid-history-key")
                self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
                self.assertEqual(self.slot_holder(), task_id)

    def test_historical_evidence_binding_mismatch_fails_closed(self):
        for field in ("request_id", "task_id", "allocation_id", "lease_generation",
                      "snapshot_digest", "image_digest", "resource_profile"):
            with self.subTest(field=field):
                self.setUp()
                task_id = self.uncertain()
                inspected = self.request(task_id, mode="inspect")
                removed = self.request(task_id)
                with self.database.connect() as connection:
                    row = connection.execute(
                        "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                        (inspected["evidence_id"],),
                    ).fetchone()
                    evidence = json.loads(row["evidence_json"])
                    if field == "lease_generation":
                        evidence[field] += 1
                    elif field in {"snapshot_digest", "image_digest"}:
                        evidence[field] = "9" * 64
                    elif field == "resource_profile":
                        evidence[field] = "other-profile"
                    else:
                        evidence[field] = "9" * 32
                    altered = seal_evidence(evidence)
                    connection.execute(
                        "UPDATE production_reconciliation_evidence SET evidence_json = ?, evidence_digest = ? "
                        "WHERE evidence_id = ?",
                        (canonical_json(altered).decode(), altered["evidence_digest"], inspected["evidence_id"]),
                    )
                with self.assertRaises(DistributedError) as refused:
                    self.decide(task_id, removed["evidence_id"], key="historical-binding")
                self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
                self.assertEqual(self.slot_holder(), task_id)

    def test_historical_request_must_match_the_authorization(self):
        task_id = self.uncertain()
        inspected = self.request(task_id, mode="inspect")
        removed = self.request(task_id)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT request_json FROM production_reconciliation_requests WHERE request_id = ?",
                (inspected["request_id"],),
            ).fetchone()
            fields = json.loads(row["request_json"])
            fields["snapshot_digest"] = "9" * 64
            altered = ReconciliationRequest.from_dict(fields)
            connection.execute(
                "UPDATE production_reconciliation_requests SET request_json = ?, request_digest = ? "
                "WHERE request_id = ?",
                (canonical_json(altered.to_dict()).decode(), altered.digest(), inspected["request_id"]),
            )
        with self.assertRaises(DistributedError) as refused:
            self.decide(task_id, removed["evidence_id"], key="historical-request")
        self.assertEqual(refused.exception.code, "reconciliation_history_invalid")
        self.assertEqual(self.slot_holder(), task_id)

    def test_failed_or_refused_operation_with_missing_bound_claim_cannot_release(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        operation_id = "f" * 32
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT evidence_json FROM production_reconciliation_evidence WHERE evidence_id = ?",
                (removed["evidence_id"],),
            ).fetchone()
            evidence = json.loads(row["evidence_json"])
            connection.execute(
                "INSERT INTO production_task_operations(operation_id, task_id, sequence, kind, arguments_digest, "
                "owner_generation, state, claim_id, created_at, updated_at) "
                "VALUES (?, ?, 999, 'status', ?, 1, 'failed', ?, 1, 1)",
                (operation_id, task_id, "a" * 64, "e" * 32),
            )
            for state in ("failed", "refused"):
                with self.subTest(state=state):
                    connection.execute("UPDATE production_task_operations SET state = ? WHERE operation_id = ?",
                                       (state, operation_id))
                    self.assertEqual(self.service._claim_conflict(connection, task_id, evidence),
                                     "operation_claim_mismatch")
            connection.execute("UPDATE production_task_operations SET claim_id = NULL WHERE operation_id = ?",
                               (operation_id,))
        self.assertTrue(self.decide(task_id, removed["evidence_id"], key="failed-unclaimed-safe")["released"])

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
        authorization = self.inspect(task_id)["authorization"]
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
        audit = self.inspect(task_id)["audit"]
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
        self.service._write_ahead(task_id, self.project_id, "remove", principal_digest(self.web_principal))
        with self.assertRaises(DistributedError) as busy:
            self.request(task_id)
        self.assertEqual(busy.exception.code, "reconciliation_in_progress")
        self.assertIn("reconciliation_request_unanswered", self.inspect(task_id)["remaining_uncertainty"])
        self.offset = task_reconciliation.REQUEST_LIFETIME_SECONDS + 1
        # Crash after the Broker removed the allocation but before Core recorded the evidence.
        restarted = TaskReconciliationService(
            self.tasks, self.authority, self.broker, broker_identity=BROKER_IDENTITY,
            allow_removal=True, clock=lambda: time.time() + self.offset,
        )
        with mock.patch.object(restarted, "_record_evidence", side_effect=KeyboardInterrupt("core stopped")):
            with self.assertRaises(KeyboardInterrupt):
                self.run_async(restarted.request_evidence(
                    task_id, project_id=self.project_id, mode="remove",
                    principal_token_hash=self.web_principal, confirm_task_id=task_id,
                ))
        self.assertFalse(self.broker.tasks[task_id]["container"])
        self.assertEqual(self.slot_holder(), task_id)
        self.assertEqual(self.tasks.task(task_id)["state"], "uncertain")
        self.offset = 2 * (task_reconciliation.REQUEST_LIFETIME_SECONDS + 1)
        recovered = self.request(task_id)
        self.assertEqual((recovered["releasable"], recovered["cleanup_outcome"]), (True, "removed"))
        generations = [item["lease_generation"] for item in self.inspect(task_id)["requests"]]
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
        self.web_principal = self.app.state.services.auth.session(self.client.cookies["synai_session"]).token_hash
        self.client.headers["X-SynAI-Session-Binding"] = login.json()["session_binding"]
        self.headers = {
            "Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"],
            "X-SynAI-Session-Binding": login.json()["session_binding"],
        }

    def path(self, task_id, suffix=""):
        return f"/api/v1/operator/production-tasks/{task_id}/reconciliation{suffix}?project_id={self.project_id}"

    def test_routes_are_unavailable_without_broker_control_composition(self):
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
        self.assertEqual(view.headers["cache-control"], "no-store")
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

    def test_operator_access_is_session_project_and_replay_scoped(self):
        self.app.state.services.task_reconciliation = self.service
        task_id = self.uncertain()
        evidence = self.client.post(self.path(task_id, "/evidence"), headers=self.headers,
                                    json={"confirm_task_id": task_id, "mode": "inspect"}).json()
        decision = {"confirm_task_id": task_id, "evidence_id": evidence["evidence_id"],
                    "decision": "retain", "idempotency_key": "owner-decision-key"}
        first = self.client.post(self.path(task_id, "/decision"), headers=self.headers, json=decision)
        self.assertEqual(first.status_code, 200, first.text)
        calls = len(self.broker.reconcile_requests)
        foreign_project = "f" * 32
        for suffix, body in (
            ("", None), ("/evidence", {"confirm_task_id": task_id, "mode": "remove"}), ("/decision", decision),
        ):
            path = self.path(task_id, suffix).replace(f"project_id={self.project_id}",
                                                       f"project_id={foreign_project}")
            response = self.client.get(path) if body is None else self.client.post(path, headers=self.headers, json=body)
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (404, "task_not_found"))
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        foreign_headers = {"Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"],
                           "X-SynAI-Session-Binding": login.json()["session_binding"]}
        for suffix, body in (
            ("", None), ("/evidence", {"confirm_task_id": task_id, "mode": "remove"}), ("/decision", decision),
        ):
            response = (other.get(self.path(task_id, suffix), headers=foreign_headers) if body is None else
                        other.post(self.path(task_id, suffix), headers=foreign_headers, json=body))
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (404, "task_not_found"))
        mismatched = other.get(self.path(task_id), headers={"X-SynAI-Session-Binding": self.headers["X-SynAI-Session-Binding"]})
        self.assertEqual((mismatched.status_code, mismatched.json()["error"]["code"]), (409, "session_changed"))
        replay = self.client.post(self.path(task_id, "/decision"), headers=self.headers, json=decision)
        self.assertTrue(replay.json()["idempotent"])
        self.assertEqual(len(self.broker.reconcile_requests), calls)
        self.assertEqual(self.slot_holder(), task_id)


class _ClosingTransport:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.closed = False

    async def reconcile(self, request, signature):
        return await self.inner.reconcile(request, signature)

    async def aclose(self) -> None:
        self.closed = True


class LauncherCompositionTests(ReconciliationHarness):
    """``create_app`` + ``create_broker_control_app`` (as ``synai.web.cli`` composes them) serve the routes."""

    def setUp(self) -> None:
        super().setUp()
        app = self.web_app()
        with TestClient(app) as client:
            login = client.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
            self.assertEqual(login.status_code, 200)
            self.session_cookie = client.cookies["synai_session"]
            self.session_binding = login.json()["session_binding"]
            self.csrf_token = login.json()["csrf_token"]
            self.web_principal = app.state.services.auth.session(self.session_cookie).token_hash

    def control(self, *, targets=True):
        missing = Path("/nonexistent/synai-credential")
        return BrokerControlConfig(
            enabled=True, port=8767, broker_ca_file=missing, core_cert_file=missing, core_key_file=missing,
            signing_key=self.authority.signing_key, deployment_id=self.authority.deployment_id,
            execution_targets=(self.target,) if targets else (),
        )

    def web_app(self):
        # The running app shares the harness data root, so the harness runner creates its tasks.
        return create_app(
            WebConfig(self.foundation.root / "data", (), initial_password=PASSWORD), provider=_Provider(),
        )

    def boot(self, *, targets=True, **wiring):
        app = self.web_app()
        control = create_broker_control_app(app, self.control(targets=targets), **wiring)
        context = TestClient(app)
        client = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        client.cookies.set("synai_session", self.session_cookie)
        client.headers["X-SynAI-Session-Binding"] = self.session_binding
        return app, control, client, {
            "Origin": ORIGIN, "X-CSRF-Token": self.csrf_token, "X-SynAI-Session-Binding": self.session_binding,
        }

    def path(self, task_id, suffix=""):
        return f"/api/v1/operator/production-tasks/{task_id}/reconciliation{suffix}?project_id={self.project_id}"

    def test_launcher_wires_read_only_reconciliation_while_broker_is_unqualified(self):
        task_id = self.uncertain()
        app, control, client, headers = self.boot()
        self.assertIsNone(app.state.services.task_reconciliation)
        self.assertEqual(client.get(self.path(task_id)).status_code, 200)
        self.assertEqual(TestClient(app).get(self.path(task_id)).status_code, 401)
        view = client.get(self.path(task_id)).json()
        self.assertEqual(view["capabilities"], {"broker_evidence": False, "allocation_removal": False})
        self.assertIn("execution_slot_held", view["remaining_uncertainty"])
        self.assertIn("allocation_removal_unproven", view["remaining_uncertainty"])
        self.assertIsNone(view["releasable_evidence_id"])
        # Both listeners share one production task authority.
        wired = app.state.services.task_reconciliation
        self.assertIs(wired.authority, control.state.authority)
        self.assertIs(wired.tasks, control.state.production_authority)
        self.assertIsInstance(wired.transport, DisabledBrokerTransport)
        self.assertEqual(client.get(self.path("0" * 32)).status_code, 404)

        body = {"confirm_task_id": task_id, "mode": "inspect"}
        self.assertEqual(client.post(self.path(task_id, "/evidence"), json=body,
                                     headers={"Origin": ORIGIN}).status_code, 403)
        for mode in ("inspect", "remove"):
            response = client.post(self.path(task_id, "/evidence"), json={**body, "mode": mode}, headers=headers)
            self.assertEqual((response.status_code, response.json()["error"]["code"]),
                             (503, "production_broker_not_qualified"))
        forced = client.post(self.path(task_id, "/decision"), headers=headers, json={
            "confirm_task_id": task_id, "evidence_id": "e" * 32,
            "decision": "release", "idempotency_key": "launcher-key-0001",
        })
        self.assertEqual(forced.status_code, 404, forced.text)
        self.assertEqual(client.get(self.path(task_id)).json()["requests"], [])
        self.assertEqual(self.broker.reconcile_requests, [])
        self.assertEqual(self.slot_holder(), task_id)
        self.assertTrue(self.broker.tasks[task_id]["container"])
        self.assert_next_task_blocked("create-key-0002")

    def test_qualified_transport_without_removal_authorization_cannot_release(self):
        task_id = self.uncertain()
        app, _, client, headers = self.boot(reconciliation_transport=self.broker, broker_identity=BROKER_IDENTITY)
        view = client.get(self.path(task_id)).json()
        self.assertEqual(view["capabilities"], {"broker_evidence": True, "allocation_removal": False})
        body = {"confirm_task_id": task_id, "mode": "remove"}
        refused = client.post(self.path(task_id, "/evidence"), json=body, headers=headers)
        self.assertEqual((refused.status_code, refused.json()["error"]["code"]),
                         (403, "reconciliation_removal_not_authorized"))
        self.assertEqual(self.broker.reconcile_requests, [])
        self.assertEqual(client.get(self.path(task_id)).json()["requests"], [])
        inspected = client.post(self.path(task_id, "/evidence"), json={**body, "mode": "inspect"}, headers=headers)
        self.assertEqual(inspected.status_code, 200, inspected.text)
        self.assertFalse(inspected.json()["releasable"])
        forced = client.post(self.path(task_id, "/decision"), headers=headers, json={
            "confirm_task_id": task_id, "evidence_id": inspected.json()["evidence_id"],
            "decision": "release", "idempotency_key": "launcher-key-0002",
        })
        self.assertEqual((forced.status_code, forced.json()["error"]["code"]),
                         (409, "reconciliation_evidence_insufficient"))
        self.assertEqual(self.slot_holder(), task_id)
        self.assertTrue(self.broker.tasks[task_id]["container"])

    def test_qualified_launcher_recovery_releases_only_after_exact_removal(self):
        task_id = self.uncertain()
        transport = _ClosingTransport(self.broker)
        _, _, client, headers = self.boot(
            reconciliation_transport=transport, broker_identity=BROKER_IDENTITY, allow_reconciliation_removal=True,
        )
        removed = client.post(self.path(task_id, "/evidence"), headers=headers,
                              json={"confirm_task_id": task_id, "mode": "remove"})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual((removed.json()["releasable"], removed.json()["cleanup_outcome"]), (True, "removed"))
        self.assertFalse(self.broker.tasks[task_id]["container"])
        self.assertEqual(self.slot_holder(), task_id)
        decision = {"confirm_task_id": task_id, "evidence_id": removed.json()["evidence_id"],
                    "decision": "release", "idempotency_key": "launcher-key-0003"}
        released = client.post(self.path(task_id, "/decision"), json=decision, headers=headers)
        self.assertEqual(released.status_code, 200, released.text)
        self.assertTrue(released.json()["released"])
        self.assertIsNone(self.slot_holder())
        again = client.post(self.path(task_id, "/decision"), json=decision, headers=headers)
        self.assertEqual(again.json(), {**released.json(), "idempotent": True})
        other, _ = self.approved("create-key-0003")
        report = self.run_async(self.runner.execute(other))
        self.assertNotEqual(report.get("failure_code"), "execution_slot_busy", report)
        client.__exit__(None, None, None)
        self.assertTrue(transport.closed)

    def test_restart_without_or_with_another_pinned_broker_cannot_use_recorded_evidence(self):
        task_id = self.uncertain()
        removed = self.request(task_id)
        self.assertTrue(removed["releasable"], removed)
        self.assertEqual(self.inspect(task_id)["releasable_evidence_id"], removed["evidence_id"])
        restarted = {
            "broker_identity_unpinned": TaskReconciliationService(
                self.tasks, self.authority, DisabledBrokerTransport(), broker_identity=None,
            ),
            "broker_identity_mismatch": TaskReconciliationService(
                self.tasks, self.authority, self.broker, broker_identity="e" * 64,
            ),
        }
        for code, service in restarted.items():
            view = self.inspect(task_id, service)
            self.assertIsNone(view["releasable_evidence_id"], code)
            self.assertIn(code, view["remaining_uncertainty"])
            with self.assertRaises(DistributedError) as refused:
                service.decide(
                    task_id, project_id=self.project_id, evidence_id=removed["evidence_id"], decision="release",
                    idempotency_key=f"restart-{code[:20]}", principal_token_hash=self.web_principal,
                    confirm_task_id=task_id,
                )
            self.assertEqual(refused.exception.status_code, 409)
            self.assertEqual(self.slot_holder(), task_id)
        retained = restarted["broker_identity_unpinned"].decide(
            task_id, project_id=self.project_id, evidence_id=removed["evidence_id"], decision="retain", idempotency_key="restart-retain-0001",
            principal_token_hash=self.web_principal, confirm_task_id=task_id,
        )
        self.assertFalse(retained["released"], retained)
        self.assertEqual((self.tasks.task(task_id)["state"], self.slot_holder()), ("uncertain", task_id))

    def test_shutdown_closes_an_injected_transport_and_releases_the_data_root(self):
        class FailingClose(_ClosingTransport):
            async def aclose(self) -> None:
                self.closed = True
                raise RuntimeError("close failed")

        for transport in (_ClosingTransport(self.broker), FailingClose(self.broker)):
            app = self.web_app()
            create_broker_control_app(
                app, self.control(), reconciliation_transport=transport, broker_identity=BROKER_IDENTITY,
            )
            with TestClient(app):
                pass  # The reconciliation service is never built.
            self.assertTrue(transport.closed)
            self.assertIsNone(app.state.services.task_reconciliation)
            # Startup acquires the data-root lock, so a clean restart proves it was released.
            with TestClient(self.web_app()):
                pass

    def test_launcher_without_production_authority_keeps_routes_unavailable(self):
        _, _, client, _ = self.boot(targets=False)
        response = client.get(self.path("a" * 32))
        self.assertEqual((response.status_code, response.json()["error"]["code"]),
                         (503, "production_reconciliation_unavailable"))

    def test_reconciliation_wiring_fails_closed(self):
        app = self.web_app()
        for invalid in (
            {"reconciliation_transport": self.broker},
            {"broker_identity": BROKER_IDENTITY},
            {"allow_reconciliation_removal": True},
            {"reconciliation_transport": self.broker, "broker_identity": "D" * 64},
            {"reconciliation_transport": self.broker, "broker_identity": "d" * 63},
        ):
            with self.assertRaises(ValueError, msg=invalid):
                create_broker_control_app(app, self.control(), **invalid)
        with self.assertRaises(ValueError):
            TaskReconciliationService(self.tasks, self.authority, self.broker, broker_identity=None)
        with self.assertRaises(ValueError):
            TaskReconciliationService(
                self.tasks, self.authority, DisabledBrokerTransport(), broker_identity=None, allow_removal=True,
            )

    def test_default_service_refuses_removal_before_any_write_ahead(self):
        task_id = self.uncertain()
        default = TaskReconciliationService(self.tasks, self.authority, self.broker, broker_identity=BROKER_IDENTITY)
        with self.assertRaises(DistributedError) as refused:
            self.run_async(default.request_evidence(
                task_id, project_id=self.project_id, mode="remove",
                principal_token_hash=self.web_principal, confirm_task_id=task_id,
            ))
        self.assertEqual((refused.exception.code, refused.exception.status_code),
                         ("reconciliation_removal_not_authorized", 403))
        self.assertEqual(self.inspect(task_id, default)["requests"], [])
        self.assertEqual(self.broker.reconcile_requests, [])

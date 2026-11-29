from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from synai.web.app import create_app
from synai.web.broker_adapter import DisabledBrokerTransport
from synai.web.config import WebConfig
from synai.web.distributed import DistributedError
from synai.web.task_authority import MAX_CHECKPOINT_BYTES, MAX_CREATION_GENERATION
from synai.web.task_controller import ProductionTaskController, production_task_controller
from synai.web.task_reconciliation import TaskReconciliationService
from synai.intelligence.worker_protocol import WorkerError
from synai.providers.base import ProviderError
from tests.test_production_tasks import TARGET_ID, ProductionTaskHarness
from tests.test_web_distributed import ORIGIN, PASSWORD, _Provider


class ProductionTaskApiHarness(ProductionTaskHarness):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(
            WebConfig(self.foundation.root / "data", (), initial_password=PASSWORD), provider=_Provider(),
        )
        self.context = TestClient(self.app)
        self.client = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        response = self.client.post(
            "/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN},
        )
        self.assertEqual(response.status_code, 200)
        self.headers = {
            "Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"],
            "X-SynAI-Session-Binding": response.json()["session_binding"],
        }
        self.client.headers["X-SynAI-Session-Binding"] = response.json()["session_binding"]
        self.web_principal = self.app.state.services.auth.session(
            self.client.cookies["synai_session"],
        ).token_hash

    def reserve_command(self, task_id, key):
        return self.tasks.request_command(
            task_id, self.web_principal, "reserve_execution", key,
            expected_state_version=self.tasks.task(task_id)["state_version"],
        )

    def reservation_body(self, task_id, key):
        return {"idempotency_key": key, "expected_state_version": self.tasks.task(task_id)["state_version"]}


class ProductionTaskReadRoutesTests(ProductionTaskApiHarness):
    def test_capability_is_authenticated_and_execution_is_not_exposed(self) -> None:
        path = "/api/v1/production-tasks/capability"
        self.assertEqual(TestClient(self.app).get(path).status_code, 401)
        response = self.client.get(path)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {
            "schema_version": 1, "admission_available": False, "execution_available": False,
            "reason": "production_broker_not_qualified", "targets": [],
        })
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks"
        body = {"snapshot_id": self.status["snapshot_id"], "target_id": TARGET_ID, "goal": "Fix add",
                "idempotency_key": "creation-key-0001", "creation_generation": 0}
        self.assertEqual(self.client.post(path, headers=self.headers, json=body).status_code, 503)
        self.assertEqual(self.client.get(path).json(), {"tasks": []})
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(),
                         {"generation": 0, "pending": None})

    def test_default_no_go_refuses_every_task_action_without_side_effects(self) -> None:
        task_id = self.create()
        base = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{task_id}"
        before = self.tasks.task(task_id)
        command = {"idempotency_key": "disabled-action-key"}
        decision = {
            "approval_id": "a" * 32, "approve": True, "expected_plan_digest": "b" * 64,
            "idempotency_key": "disabled-decision-key",
        }
        reservation = {"idempotency_key": command["idempotency_key"], "expected_state_version": before["state_version"]}
        for action, body in (("prepare", command), ("decision", decision),
                             ("execute/reserve", reservation), ("execute", command), ("cancel", command)):
            with self.subTest(action=action):
                response = self.client.post(f"{base}/{action}", headers=self.headers, json=body)
                self.assertEqual((response.status_code, response.json()["error"]["code"]),
                                 (503, "production_broker_not_qualified"))
        after = self.tasks.task(task_id)
        self.assertEqual((after["state"], after["state_version"]), (before["state"], before["state_version"]))
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.app.state.services.task_controller)

    def test_production_list_is_session_and_project_scoped(self) -> None:
        task_id = self.create()
        self.create(key="other-session-key", principal_token_hash="a" * 64)
        other_project = self.registry.create_project("Other project", "other-project-key")
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks"
        self.assertEqual(TestClient(self.app).get(path).status_code, 401)
        response = self.client.get(path)
        self.assertEqual(response.headers["cache-control"], "no-store")
        tasks = response.json()["tasks"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["task_id"], task_id)
        self.assertEqual(tasks[0]["project_id"], self.project_id)
        self.assertEqual(tasks[0]["snapshot_id"], self.status["snapshot_id"])
        self.assertEqual((tasks[0]["state"], tasks[0]["state_version"]), ("created", 1))
        self.assertEqual(set(tasks[0]), {
            "task_id", "project_id", "snapshot_id", "state", "state_version", "failure_code",
            "created_at", "updated_at",
        })
        other_path = f"/api/v1/logical-projects/{other_project.project_id}/production-tasks"
        self.assertEqual(self.client.get(other_path).json(), {"tasks": []})
        self.assertEqual(self.client.get("/api/v1/logical-projects/" + "f" * 32 + "/production-tasks").status_code, 404)
        # A separate authenticated session cannot read the creator's task.
        other = TestClient(self.app)
        login = other.post(
            "/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN},
        )
        self.assertEqual(login.status_code, 200)
        other.headers["X-SynAI-Session-Binding"] = login.json()["session_binding"]
        self.assertEqual(other.get(path).json(), {"tasks": []})

    def test_details_plan_events_and_result_are_bound_and_bounded(self) -> None:
        task_id, approval = self.prepared()
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{task_id}"
        detail = self.client.get(path)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.headers["cache-control"], "no-store")
        body = detail.json()
        self.assertEqual(body["state"], "awaiting_approval")
        self.assertEqual(body["approval"]["plan_digest"], approval["plan_digest"])
        self.assertEqual(body["approval"]["scope"], approval["scope"])
        self.assertEqual(body["approval"]["image_profile_id"], self.target.image_profile_id)
        self.assertEqual(body["image_profile_id"], self.target.image_profile_id)
        self.assertEqual(body["plan"]["steps"][0]["paths"], ["app/calc.py"])
        self.assertEqual(body["route_models"]["implementation"], "coder")
        self.assertIsNone(body["result"])
        self.assertNotIn(self.web_principal, detail.text)
        self.assertNotIn("endpoint_fingerprint", detail.text)
        first = self.client.get(path + "/events?limit=2").json()
        self.assertTrue(first["has_more"])
        last_version = first["events"][-1]["state_version"]
        second = self.client.get(path + f"/events?after_version={last_version}&limit=200").json()
        self.assertEqual(
            [event["state_version"] for event in first["events"] + second["events"]],
            list(range(1, body["state_version"] + 1)),
        )
        self.assertFalse(second["has_more"])
        self.tasks.decide_approval(
            task_id, approval["approval_id"], principal_token_hash=self.web_principal, approve=True,
            expected_plan_digest=approval["plan_digest"], decision_key="web-decision-0001",
        )
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "completed")
        final = self.client.get(path).json()
        self.assertEqual(final["state"], "completed")
        self.assertEqual(final["progress"]["completed_steps"], ["step-1"])
        self.assertEqual(final["progress"]["verification_history"][0]["outcome"], "passed")
        self.assertIn("-    return a - b", final["result"]["diff"])
        self.assertFalse(final["result"]["client_workspace_modified"])
        self.assertLessEqual(len(final["result"]["diff"]), 64 * 1024)

    def test_details_accept_preexisting_multibyte_checkpoint_within_old_limit(self) -> None:
        task_id = self.create("legacy-multibyte-checkpoint")
        serialized = json.dumps(
            {"completed_steps": ["\U0001f600" * (MAX_CHECKPOINT_BYTES - 64)]},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        self.assertLessEqual(len(serialized), MAX_CHECKPOINT_BYTES)
        self.assertGreater(len(serialized.encode("utf-8")), MAX_CHECKPOINT_BYTES)
        self.sql("UPDATE production_tasks SET checkpoint_json = ? WHERE task_id = ?", (serialized, task_id))
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{task_id}"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.text[:1000])
        self.assertEqual(len(response.json()["progress"]["completed_steps"][0]), MAX_CHECKPOINT_BYTES - 64)

    def test_details_report_durable_commands_before_workers_start(self) -> None:
        preparing = self.create("pending-prepare-task")
        prepare_path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{preparing}"
        initial = self.client.get(prepare_path).json()
        self.assertFalse(initial["preparation_requested"])
        self.assertFalse(initial["execution_requested"])
        self.tasks.request_command(preparing, self.web_principal, "prepare", "pending-prepare-key")
        queued = self.client.get(prepare_path).json()
        self.assertEqual((queued["state"], queued["preparation_requested"], queued["execution_requested"]),
                         ("created", True, False))

        executing, _ = self.approved("pending-execute-task")
        execute_path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{executing}"
        self.reserve_command(executing, "pending-execute-key")
        reserved = self.client.get(execute_path).json()
        self.assertEqual((reserved["state"], reserved["execution_reserved"], reserved["execution_requested"]),
                         ("approved", True, False))
        self.tasks.request_command(executing, self.web_principal, "execute", "pending-execute-key")
        queued = self.client.get(execute_path).json()
        self.assertEqual((queued["state"], queued["execution_requested"]), ("approved", True))
        self.assertEqual(self.broker.requests, [])

    def test_details_refuse_foreign_or_tampered_records(self) -> None:
        task_id, _ = self.prepared()
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{task_id}"
        self.assertEqual(TestClient(self.app).get(path).status_code, 401)
        other_project = self.registry.create_project("Other project", "other-project-key")
        foreign = f"/api/v1/logical-projects/{other_project.project_id}/production-tasks/{task_id}"
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(self.client.get(foreign + "/events").status_code, 404)
        other = TestClient(self.app)
        login = other.post(
            "/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN},
        )
        self.assertEqual(login.status_code, 200)
        other.headers["X-SynAI-Session-Binding"] = login.json()["session_binding"]
        self.assertEqual(other.get(path).status_code, 404)
        task = self.tasks.task(task_id)
        plan = json.loads(task["plan_json"])
        plan["goal"] = "tampered"
        self.sql("UPDATE production_tasks SET plan_json = ? WHERE task_id = ?", (json.dumps(plan), task_id))
        refused = self.client.get(path)
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["error"]["code"], "task_record_invalid")

    def test_legacy_diff_completeness_is_unknown(self) -> None:
        task_id, _ = self.approved()
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "completed")
        result = json.loads(self.tasks.task(task_id)["result_json"])
        del result["diff_incomplete"]
        serialized = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digest = hashlib.sha256(serialized.encode()).hexdigest()
        self.sql("UPDATE production_tasks SET result_json = ?, result_digest = ? WHERE task_id = ?",
                 (serialized, digest, task_id))
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks/{task_id}"
        self.assertIsNone(self.client.get(path).json()["result"]["diff_incomplete"])

    def test_reads_refuse_missing_or_replaced_session_binding(self) -> None:
        task_id = self.create()
        base = f"/api/v1/logical-projects/{self.project_id}/production-tasks"
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        binding = login.json()["session_binding"]
        for path in (base, f"{base}/{task_id}", f"{base}/{task_id}/events"):
            self.assertEqual(other.get(path).status_code, 422)
            mismatch = other.get(path, headers={"X-SynAI-Session-Binding": self.headers["X-SynAI-Session-Binding"]})
            self.assertEqual(mismatch.status_code, 409)
            self.assertEqual(mismatch.json()["error"]["code"], "session_changed")
            correct = other.get(path, headers={"X-SynAI-Session-Binding": binding})
            self.assertEqual(correct.status_code, 200 if path == base else 404)


class ProductionTaskApiIntegrationTests(ProductionTaskApiHarness):
    def setUp(self) -> None:
        super().setUp()
        self.controller = ProductionTaskController(self.runner)
        self.app.dependency_overrides[production_task_controller] = lambda: self.controller
        self.path = f"/api/v1/logical-projects/{self.project_id}/production-tasks"
        self.generation = 0
        self.key_generations = {}

    def body(self, key="api-create-0001"):
        return {
            "snapshot_id": self.status["snapshot_id"], "target_id": TARGET_ID,
            "goal": "Fix add so that it returns the sum.", "idempotency_key": key,
            "creation_generation": self.key_generations.get(key, self.generation),
        }

    def create_api(self, key="api-create-0001"):
        body = self.body(key)
        response = self.client.post(self.path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        task_id = response.json()["task_id"]
        self.key_generations[key] = body["creation_generation"]
        acknowledged = self.client.post("/api/v1/production-task-creation/acknowledge", headers=self.headers,
                                        json={"task_id": task_id, "generation": body["creation_generation"]})
        self.assertEqual(acknowledged.status_code, 200, acknowledged.text)
        self.generation = acknowledged.json()["generation"]
        return task_id

    def test_execution_reservation_is_session_bound_and_never_dispatches_by_itself(self):
        task_id, _ = self.approved("execution-reservation-test")
        base = f"{self.path}/{task_id}"
        body = {"idempotency_key": "execution-reservation-key"}
        reservation = self.reservation_body(task_id, body["idempotency_key"])
        missing = self.client.post(f"{base}/execute", json=body, headers=self.headers)
        self.assertEqual((missing.status_code, missing.json()["error"]["code"]),
                         (409, "task_execution_reservation_missing"))
        self.assertEqual(self.client.post(
            f"{base}/execute/reserve", json=reservation,
            headers={"Origin": ORIGIN, "X-SynAI-Session-Binding": self.headers["X-SynAI-Session-Binding"]},
        ).status_code, 403)
        first = self.client.post(f"{base}/execute/reserve", json=reservation, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertTrue(first.json()["new_request"])
        self.assertFalse(self.client.post(f"{base}/execute/reserve", json=reservation, headers=self.headers).json()["new_request"])
        conflict = self.client.post(
            f"{base}/execute/reserve", json={**reservation, "idempotency_key": "different-reservation-key"}, headers=self.headers,
        )
        self.assertEqual((conflict.status_code, conflict.json()["error"]["code"]), (409, "idempotency_conflict"))
        detail = self.client.get(base).json()
        self.assertTrue(detail["execution_reserved"])
        self.assertFalse(detail["execution_requested"])
        self.assertFalse(detail["execution_reservation_invalid"])
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        with self.assertRaises(DistributedError) as uncommitted:
            self.tasks.admit(owner)
        self.assertEqual(uncommitted.exception.code, "task_execution_missing")
        self.tasks.release_owner(owner)
        with patch.object(self.runner, "_execute_owned", new_callable=AsyncMock) as execute:
            with self.assertRaises(DistributedError) as blocked:
                self.run_async(self.runner.execute(task_id))
        self.assertEqual(blocked.exception.code, "task_execution_missing")
        execute.assert_not_awaited()
        wrong_key = self.client.post(
            f"{base}/execute", json={"idempotency_key": "different-reservation-key"}, headers=self.headers,
        )
        self.assertEqual((wrong_key.status_code, wrong_key.json()["error"]["code"]), (409, "idempotency_conflict"))
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        foreign = other.post(f"{base}/execute/reserve", json=reservation, headers={
            "Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"],
            "X-SynAI-Session-Binding": login.json()["session_binding"],
        })
        self.assertEqual(foreign.status_code, 404)
        other_project = self.registry.create_project("Other execution project", "other-execution-project")
        foreign_project = f"/api/v1/logical-projects/{other_project.project_id}/production-tasks/{task_id}"
        self.assertEqual(self.client.post(f"{foreign_project}/execute/reserve", json=reservation, headers=self.headers).status_code, 404)
        self.assertEqual(TestClient(self.app).post(f"{base}/execute/reserve", json=reservation).status_code, 401)
        cancelled = self.client.post(f"{base}/cancel", json={"idempotency_key": "reservation-cancel"}, headers=self.headers)
        self.assertEqual(cancelled.json()["state"], "cancelled")
        self.assertEqual(self.client.post(f"{base}/execute", json=body, headers=self.headers).status_code, 409)
        self.assertEqual(self.broker.requests, [])

    def test_concurrent_same_key_execution_reservations_commit_once(self):
        task_id, _ = self.approved("concurrent-execution-reservation")
        barrier = threading.Barrier(2)
        version = self.tasks.task(task_id)["state_version"]

        def reserve():
            barrier.wait(timeout=5)
            return self.tasks.request_command(
                task_id, self.web_principal, "reserve_execution", "same-reservation-key",
                expected_state_version=version,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: reserve(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        self.assertEqual(self.broker.requests, [])

    def test_execution_event_cannot_precede_its_reservation(self):
        task_id, _ = self.approved("execution-event-order")
        key = "execution-event-order-key"
        self.reserve_command(task_id, key)
        self.tasks.request_command(task_id, self.web_principal, "execute", key)
        reserve_key = f"task-command:{task_id}:reserve_execution"
        execute_key = f"task-command:{task_id}:execute"
        with self.database.connect() as connection:
            reserve_version = connection.execute(
                "SELECT state_version FROM production_task_events WHERE event_key = ?", (reserve_key,),
            ).fetchone()[0]
            execute_version = connection.execute(
                "SELECT state_version FROM production_task_events WHERE event_key = ?", (execute_key,),
            ).fetchone()[0]
            connection.execute(
                "UPDATE production_task_events SET state_version = ? WHERE event_key = ?",
                (execute_version + 1, reserve_key),
            )
            connection.execute(
                "UPDATE production_task_events SET state_version = ? WHERE event_key = ?",
                (reserve_version, execute_key),
            )
            connection.execute(
                "UPDATE production_task_events SET state_version = ? WHERE event_key = ?",
                (execute_version, reserve_key),
            )
        with self.assertRaises(DistributedError) as replay:
            self.tasks.request_command(task_id, self.web_principal, "execute", key)
        self.assertEqual(replay.exception.code, "task_record_invalid")
        self.assertTrue(self.client.get(f"{self.path}/{task_id}").json()["execution_reservation_invalid"])
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        with self.assertRaises(DistributedError) as admission:
            self.tasks.admit(owner)
        self.assertEqual(admission.exception.code, "task_record_invalid")
        self.assertIsNone(self.slot_holder())
        self.assertEqual(self.broker.requests, [])

    def test_recovery_does_not_run_a_request_bound_to_a_replaced_approval(self):
        task_id, approval = self.approved("stale-recovery-approval")
        key = "stale-recovery-execution"
        reserved_version = self.tasks.task(task_id)["state_version"]
        self.reserve_command(task_id, key)
        self.tasks.request_command(task_id, self.web_principal, "execute", key)
        row = self.tasks.task(task_id)
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        plan = {**json.loads(row["plan_json"]), "plan_id": "6" * 32}
        self.tasks.record_plan(owner, plan, json.loads(row["route_json"]))
        replacement = self.tasks.request_approval(owner, approval["scope"])
        self.tasks.release_owner(owner)
        self.tasks.decide_approval(
            task_id, replacement["approval_id"], principal_token_hash=self.web_principal, approve=True,
            expected_plan_digest=replacement["plan_digest"], decision_key="replacement-recovery-decision",
        )
        for command in ("reserve_execution", "execute"):
            with self.subTest(command=command):
                with self.assertRaises(DistributedError) as replay:
                    self.tasks.request_command(
                        task_id, self.web_principal, command, key,
                        expected_state_version=reserved_version if command == "reserve_execution" else None,
                    )
                self.assertEqual(replay.exception.code, "task_execution_reservation_stale")
        with patch.object(self.controller, "_schedule") as schedule:
            self.client.portal.call(self.controller._recover)
        schedule.assert_not_called()
        with patch.object(self.runner, "_execute_owned", new_callable=AsyncMock) as execute:
            with self.assertRaises(DistributedError) as blocked:
                self.run_async(self.runner.execute(task_id))
            self.client.portal.call(self.controller._run, task_id, "execute", threading.Event())
        self.assertEqual(blocked.exception.code, "task_execution_reservation_stale")
        execute.assert_not_awaited()
        self.assertEqual(self.tasks.task(task_id)["state"], "approved")
        current_approval = self.client.get(f"{self.path}/{task_id}").json()["approval"]
        self.assertEqual(current_approval["approval_id"], replacement["approval_id"])
        self.assertEqual(current_approval["decision"], "approved")
        self.assertTrue(self.client.get(f"{self.path}/{task_id}").json()["execution_reservation_invalid"])
        self.assertIsNone(self.slot_holder())
        self.assertEqual(self.broker.requests, [])

    def test_execution_event_must_belong_to_task_and_current_version(self):
        for corruption in ("foreign_task", "future_version"):
            with self.subTest(corruption=corruption):
                task_id, _ = self.approved(f"execution-invalid-{corruption}")
                key = f"invalid-command-{corruption}"
                self.reserve_command(task_id, key)
                self.tasks.request_command(task_id, self.web_principal, "execute", key)
                foreign = self.create(f"foreign-command-{corruption}")
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE production_task_events SET task_id = ?, state_version = ? WHERE event_key = ?",
                        (foreign if corruption == "foreign_task" else task_id,
                         self.tasks.task(task_id)["state_version"] + 100,
                         f"task-command:{task_id}:execute"),
                    )
                with self.assertRaises(DistributedError) as replay:
                    self.tasks.request_command(task_id, self.web_principal, "execute", key)
                self.assertEqual(replay.exception.code, "task_record_invalid")
                self.assertTrue(self.client.get(f"{self.path}/{task_id}").json()["execution_reservation_invalid"])
                owner = self.tasks.acquire_owner(task_id, "05" * 16)
                with self.assertRaises(DistributedError) as admission:
                    self.tasks.admit(owner)
                self.assertEqual(admission.exception.code, "task_record_invalid")
                self.tasks.release_owner(owner)
                self.assertIsNone(self.slot_holder())
                self.assertEqual(self.broker.requests, [])

    def test_execution_reservation_requires_the_exact_displayed_task_version(self):
        task_id, _ = self.approved("execution-displayed-version")
        version = self.tasks.task(task_id)["state_version"]
        path = f"{self.path}/{task_id}/execute/reserve"
        body = {"idempotency_key": "displayed-version-key", "expected_state_version": version - 1}
        stale = self.client.post(path, json=body, headers=self.headers)
        self.assertEqual((stale.status_code, stale.json()["error"]["code"]), (409, "task_state_conflict"))
        detail = self.client.get(f"{self.path}/{task_id}").json()
        self.assertFalse(detail["execution_reserved"])
        accepted = self.client.post(path, json={**body, "expected_state_version": version}, headers=self.headers)
        self.assertTrue(accepted.json()["new_request"])
        replay = self.client.post(path, json=body, headers=self.headers)
        self.assertEqual((replay.status_code, replay.json()["error"]["code"]), (409, "idempotency_conflict"))
        self.assertEqual(self.broker.requests, [])

    def test_concurrent_different_execution_reservations_cannot_both_win(self):
        task_id, _ = self.approved("competing-execution-reservations")
        barrier = threading.Barrier(2)
        version = self.tasks.task(task_id)["state_version"]

        def reserve(key):
            barrier.wait(timeout=5)
            try:
                return self.tasks.request_command(
                    task_id, self.web_principal, "reserve_execution", key, expected_state_version=version,
                )
            except DistributedError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, ("execution-tab-one", "execution-tab-two")))
        self.assertCountEqual(results, [True, "idempotency_conflict"])
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        self.assertEqual(self.broker.requests, [])

    def test_tampered_execution_reservation_never_dispatches(self):
        task_id, _ = self.approved("tampered-execution-reservation")
        key = "tampered-reservation-key"
        self.reserve_command(task_id, key)
        digest = hashlib.sha256(key.encode()).hexdigest()
        duplicate = f'{{"command":"execute","command":"reserve_execution","key_digest":"{digest}"}}'
        self.sql("UPDATE production_task_events SET detail_json = ? WHERE event_key = ?",
                 (duplicate, f"task-command:{task_id}:reserve_execution"))
        response = self.client.post(f"{self.path}/{task_id}/execute",
                                    json={"idempotency_key": key}, headers=self.headers)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "task_record_invalid"))
        self.sql("UPDATE production_task_events SET detail_json = ? WHERE event_key = ?",
                 ("x" * 5000, f"task-command:{task_id}:reserve_execution"))
        response = self.client.post(f"{self.path}/{task_id}/execute",
                                    json={"idempotency_key": key}, headers=self.headers)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "task_record_invalid"))
        with self.database.connect() as connection:
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024)
            with self.assertRaises(DistributedError):
                self.tasks._command_record(connection, task_id, "reserve_execution")
            self.assertEqual(connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH), 1024)
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())

    def test_execution_reservation_cannot_cross_a_reapproved_plan(self):
        for stage in ("before", "reserved", "committed"):
            with self.subTest(stage=stage):
                task_id, approval = self.approved(f"replanned-reservation-{stage}")
                key = f"replanned-execution-key-{stage}"
                displayed_version = self.tasks.task(task_id)["state_version"]
                if stage != "before":
                    self.reserve_command(task_id, key)
                if stage == "committed":
                    self.tasks.request_command(task_id, self.web_principal, "execute", key)
                owner = self.tasks.acquire_owner(task_id, "05" * 16)
                previous = self.tasks.task(task_id)
                plan = {**json.loads(previous["plan_json"]), "plan_id": "6" * 32}
                self.tasks.record_plan(owner, plan, json.loads(previous["route_json"]))
                replacement = self.tasks.request_approval(owner, approval["scope"])
                self.tasks.release_owner(owner)
                self.tasks.decide_approval(
                    task_id, replacement["approval_id"], principal_token_hash=self.web_principal, approve=True,
                    expected_plan_digest=replacement["plan_digest"], decision_key=f"new-plan-decision-{stage}",
                )
                if stage == "before":
                    with self.assertRaises(DistributedError) as refused:
                        self.tasks.request_command(
                            task_id, self.web_principal, "reserve_execution", key,
                            expected_state_version=displayed_version,
                        )
                elif stage == "committed":
                    owner = self.tasks.acquire_owner(task_id, "07" * 16)
                    with self.assertRaises(DistributedError) as refused:
                        self.tasks.admit(owner)
                    self.tasks.release_owner(owner)
                else:
                    with self.assertRaises(DistributedError) as refused:
                        self.tasks.request_command(task_id, self.web_principal, "execute", key)
                self.assertEqual(refused.exception.code, "task_state_conflict" if stage == "before"
                                 else "task_execution_reservation_stale")
                self.assertIsNone(self.slot_holder())
                self.assertEqual(self.broker.requests, [])

    def test_legacy_unreserved_execution_is_not_recovered_or_admitted(self):
        key = "legacy-execution-key"
        def legacy_command(task_id):
            with self.tasks.transaction() as connection:
                row = self.tasks._task(connection, task_id)
                version = row["state_version"] + 1
                timestamp = int(time.time())
                connection.execute(
                    "UPDATE production_tasks SET state_version = ?, updated_at = ? WHERE task_id = ?",
                    (version, timestamp, task_id),
                )
                self.tasks._event(
                    connection, task_id, version, row["state"], row["state"], row["owner_generation"],
                    {"command": "execute", "key_digest": hashlib.sha256(key.encode()).hexdigest()}, timestamp,
                    event_key=f"task-command:{task_id}:execute",
                )
        task_id, _ = self.approved("legacy-unreserved-execution")
        legacy_command(task_id)
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        detail = self.client.get(f"{self.path}/{task_id}").json()
        self.assertEqual((detail["execution_reserved"], detail["execution_requested"]), (False, True))
        replay = self.client.post(f"{self.path}/{task_id}/execute",
                                  json={"idempotency_key": key}, headers=self.headers)
        self.assertEqual((replay.status_code, replay.json()["error"]["code"]),
                         (409, "task_execution_reservation_missing"))
        reservation = self.client.post(
            f"{self.path}/{task_id}/execute/reserve", json=self.reservation_body(task_id, key), headers=self.headers,
        )
        self.assertEqual((reservation.status_code, reservation.json()["error"]["code"]),
                         (409, "task_execution_already_requested"))
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        response = self.client.post(
            f"{self.path}/{task_id}/cancel", json={"idempotency_key": "legacy-execution-cancel"}, headers=self.headers,
        )
        self.assertEqual(response.json()["state"], "cancelled")
        other, _ = self.approved("legacy-unreserved-admission")
        legacy_command(other)
        owner = self.tasks.acquire_owner(other, "09" * 16)
        with self.assertRaises(DistributedError) as refused:
            self.tasks.admit(owner)
        self.assertEqual(refused.exception.code, "task_execution_reservation_missing")
        self.tasks.release_owner(owner)
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())

    def test_creation_recovery_fences_delayed_and_cross_tab_requests(self):
        body = self.body()
        created = self.client.post(self.path, json=body, headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        task_id = created.json()["task_id"]
        recovery = self.client.get("/api/v1/production-task-creation")
        self.assertEqual(recovery.headers["cache-control"], "no-store")
        self.assertEqual(recovery.json(), {"generation": 0, "pending": {
            "task_id": task_id, "project_id": self.project_id, "snapshot_id": body["snapshot_id"],
            "target_id": body["target_id"], "goal": body["goal"], "idempotency_key": body["idempotency_key"],
        }})
        self.assertEqual(self.client.post(self.path, json=body, headers=self.headers).json()["task_id"], task_id)
        changed = self.client.post(self.path, json={**body, "goal": "different"}, headers=self.headers)
        self.assertEqual((changed.status_code, changed.json()["error"]["code"]), (409, "idempotency_conflict"))
        other = self.client.post(self.path, json={**body, "idempotency_key": "other-tab-key-0001"}, headers=self.headers)
        self.assertEqual((other.status_code, other.json()["error"]["code"]), (409, "task_creation_pending"))
        ack_body = {"task_id": task_id, "generation": 0}
        ack_path = "/api/v1/production-task-creation/acknowledge"
        self.assertEqual(self.client.post(ack_path, json=ack_body, headers={"Origin": ORIGIN}).status_code, 403)
        self.assertEqual(self.client.post(ack_path, json=ack_body, headers=self.headers).json()["generation"], 1)
        delayed = self.client.post(self.path, json={**body, "idempotency_key": "delayed-key-0001"}, headers=self.headers)
        self.assertEqual((delayed.status_code, delayed.json()["error"]["code"]), (409, "task_creation_stale"))
        self.assertEqual(self.client.post(self.path, json=body, headers=self.headers).json()["task_id"], task_id)
        next_body = {**body, "creation_generation": 1, "idempotency_key": "next-create-0001"}
        next_task = self.client.post(self.path, json=next_body, headers=self.headers).json()["task_id"]
        replay_ack = self.client.post(ack_path, json=ack_body, headers=self.headers)
        self.assertEqual(replay_ack.json()["generation"], 1)
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"], next_task)

    def test_creation_concurrent_same_key_and_session_isolation(self):
        body = self.body()
        barrier = threading.Barrier(2)
        def create():
            barrier.wait(timeout=5)
            return self.client.post(self.path, json=body, headers=self.headers)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: create(), range(2)))
        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.assertEqual(responses[0].json()["task_id"], responses[1].json()["task_id"])
        task_id = responses[0].json()["task_id"]
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        foreign = {
            "Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"],
            "X-SynAI-Session-Binding": login.json()["session_binding"],
        }
        self.assertEqual(other.get("/api/v1/production-task-creation", headers=foreign).json(),
                         {"generation": 0, "pending": None})
        self.assertEqual(other.post(
            "/api/v1/production-task-creation/acknowledge", headers=foreign,
            json={"task_id": task_id, "generation": 0},
        ).status_code, 404)
        stale_binding = other.get("/api/v1/production-task-creation", headers={
            "X-SynAI-Session-Binding": self.headers["X-SynAI-Session-Binding"],
        })
        self.assertEqual((stale_binding.status_code, stale_binding.json()["error"]["code"]), (409, "session_changed"))
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"], task_id)

    def test_cross_tab_csrf_rotation_refuses_stale_mutation_without_replay(self):
        other = TestClient(self.app)
        other.cookies.set("synai_session", self.client.cookies["synai_session"])
        refreshed = other.post("/api/v1/auth/csrf", headers={"Origin": ORIGIN})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["session_binding"], self.headers["X-SynAI-Session-Binding"])
        stale = self.client.post(self.path, json=self.body(), headers=self.headers)
        self.assertEqual((stale.status_code, stale.json()["error"]["code"]), (403, "csrf_rejected"))
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(),
                         {"generation": 0, "pending": None})
        other_headers = {
            "Origin": ORIGIN, "X-CSRF-Token": refreshed.json()["csrf_token"],
            "X-SynAI-Session-Binding": refreshed.json()["session_binding"],
        }
        created = other.post(self.path, json=self.body(), headers=other_headers)
        self.assertEqual(created.status_code, 200, created.text)
        rotated = self.client.post("/api/v1/auth/csrf", headers={"Origin": ORIGIN})
        self.headers["X-CSRF-Token"] = rotated.json()["csrf_token"]
        replay = self.client.post(self.path, json=self.body(), headers=self.headers)
        self.assertEqual((replay.status_code, replay.json()["task_id"]), (200, created.json()["task_id"]))

    def test_creation_concurrent_different_keys_after_empty_recovery_is_fenced(self):
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(),
                         {"generation": 0, "pending": None})
        bodies = [self.body("tab-create-key-001"), self.body("tab-create-key-002")]
        barrier = threading.Barrier(2)
        def create(body):
            barrier.wait(timeout=5)
            return self.client.post(self.path, json=body, headers=self.headers)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(create, bodies))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        winner = next(index for index, response in enumerate(responses) if response.status_code == 200)
        task_id = responses[winner].json()["task_id"]
        self.assertEqual(responses[1 - winner].json()["error"]["code"], "task_creation_pending")
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"], task_id)
        ack = self.client.post("/api/v1/production-task-creation/acknowledge", headers=self.headers,
                               json={"task_id": task_id, "generation": 0})
        self.assertEqual(ack.status_code, 200)
        delayed = self.client.post(self.path, json=bodies[1 - winner], headers=self.headers)
        self.assertEqual((delayed.status_code, delayed.json()["error"]["code"]), (409, "task_creation_stale"))
        self.assertEqual(self.client.post(self.path, json=bodies[winner], headers=self.headers).json()["task_id"],
                         task_id)
        self.assertEqual(len(self.client.get(self.path).json()["tasks"]), 1)

    def test_v15_migration_preserves_existing_tasks_and_initializes_recovery(self):
        legacy = self.create("legacy-create-key")
        other_legacy = self.create("other-legacy-key")
        with self.database.connect() as connection:
            connection.execute("DROP INDEX production_tasks_creation_generation")
            connection.execute("DROP INDEX production_tasks_legacy_creation_pending")
            connection.execute("ALTER TABLE production_tasks DROP COLUMN creation_legacy")
            connection.execute("ALTER TABLE production_tasks DROP COLUMN creation_generation")
            connection.execute("ALTER TABLE production_tasks DROP COLUMN creation_acknowledged_at")
            connection.execute("ALTER TABLE sessions DROP COLUMN task_creation_pending")
            connection.execute("ALTER TABLE sessions DROP COLUMN task_creation_generation")
            connection.execute("PRAGMA user_version = 15")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.database.SCHEMA_VERSION)
            row = connection.execute(
                "SELECT creation_generation, creation_acknowledged_at, creation_legacy "
                "FROM production_tasks WHERE task_id = ?",
                (legacy,),
            ).fetchone()
            self.assertEqual(tuple(row), (None, None, 1))
            plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT task_id FROM production_tasks WHERE principal_digest = ? "
                "AND creation_legacy = 1 AND creation_acknowledged_at IS NULL "
                "ORDER BY created_at, task_id LIMIT 1", ("a" * 64,),
            ).fetchall()
            self.assertTrue(any("production_tasks_legacy_creation_pending" in item["detail"] for item in plan), plan)
            self.assertFalse(any("USE TEMP B-TREE" in item["detail"] for item in plan), plan)
        recovered = self.client.get("/api/v1/production-task-creation").json()
        self.assertEqual(recovered["generation"], 0)
        first = recovered["pending"]["task_id"]
        self.assertIn(first, (legacy, other_legacy))
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        other.headers["X-SynAI-Session-Binding"] = login.json()["session_binding"]
        other_headers = {
            "Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"],
            "X-SynAI-Session-Binding": login.json()["session_binding"],
        }
        self.assertEqual(other.get("/api/v1/production-task-creation").json(),
                         {"generation": 0, "pending": None})
        self.assertEqual(other.post(
            "/api/v1/production-task-creation/acknowledge", json={"task_id": first, "generation": 0},
            headers=other_headers,
        ).status_code, 404)
        blocked = self.client.post(self.path, json=self.body("new-create-key"), headers=self.headers)
        self.assertEqual((blocked.status_code, blocked.json()["error"]["code"]), (409, "task_creation_pending"))
        replay = self.client.post(self.path, json=self.body("legacy-create-key"), headers=self.headers)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["task_id"], legacy)
        conflict = {**self.body("legacy-create-key"), "goal": "A different task"}
        self.assertEqual(self.client.post(self.path, json=conflict, headers=self.headers).status_code, 409)
        first_ack = {"task_id": first, "generation": 0}
        barrier = threading.Barrier(2)
        def acknowledge():
            barrier.wait(timeout=5)
            return self.client.post(
                "/api/v1/production-task-creation/acknowledge", json=first_ack, headers=self.headers,
            )
        def concurrent_create():
            barrier.wait(timeout=5)
            return self.client.post(self.path, json=self.body("concurrent-legacy-key"), headers=self.headers)
        with ThreadPoolExecutor(max_workers=2) as pool:
            ack_future, create_future = pool.submit(acknowledge), pool.submit(concurrent_create)
            self.assertEqual(ack_future.result().status_code, 200)
            concurrent = create_future.result()
        self.assertEqual(concurrent.status_code, 409)
        self.assertIn(concurrent.json()["error"]["code"], {"task_creation_pending", "task_creation_stale"})
        recovered = self.client.get("/api/v1/production-task-creation").json()
        second = recovered["pending"]["task_id"]
        self.assertEqual({first, second}, {legacy, other_legacy})
        self.assertEqual(recovered["generation"], 1)
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge", json=first_ack, headers=self.headers,
        ).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(), recovered)
        stale = self.client.post(self.path, json=self.body("delayed-new-key"), headers=self.headers)
        self.assertEqual((stale.status_code, stale.json()["error"]["code"]), (409, "task_creation_stale"))
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge", json={"task_id": second, "generation": 1},
            headers=self.headers,
        ).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(),
                         {"generation": 2, "pending": None})
        replay_after_ack = self.client.post(
            self.path, json={**self.body("legacy-create-key"), "creation_generation": 2}, headers=self.headers,
        )
        self.assertEqual((replay_after_ack.status_code, replay_after_ack.json()["task_id"]), (200, legacy))
        self.generation = 2
        self.assertNotIn(self.create_api(), {legacy, other_legacy})

    def test_v16_upgrade_recovers_existing_pending_before_legacy_backlog(self):
        legacy = self.create("legacy-v16-key")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_tasks SET creation_generation = NULL, creation_acknowledged_at = NULL "
                "WHERE task_id = ?", (legacy,),
            )
            connection.execute(
                "UPDATE sessions SET task_creation_generation = 0 WHERE token_hash = ?", (self.web_principal,),
            )
        created = self.client.post(self.path, json=self.body("pending-v16-key"), headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        pending = created.json()["task_id"]
        with self.database.connect() as connection:
            connection.execute("DROP INDEX production_tasks_legacy_creation_pending")
            connection.execute("ALTER TABLE production_tasks DROP COLUMN creation_legacy")
            connection.execute("PRAGMA user_version = 16")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.database.SCHEMA_VERSION)
        recovered = self.client.get("/api/v1/production-task-creation").json()
        self.assertEqual((recovered["generation"], recovered["pending"]["task_id"]), (0, pending))
        acknowledged = self.client.post(
            "/api/v1/production-task-creation/acknowledge", headers=self.headers,
            json={"task_id": pending, "generation": 0},
        )
        self.assertEqual(acknowledged.status_code, 200, acknowledged.text)
        recovered = self.client.get("/api/v1/production-task-creation").json()
        self.assertEqual((recovered["generation"], recovered["pending"]["task_id"]), (1, legacy))
        blocked = self.client.post(
            self.path, json={**self.body("fresh-v17-key"), "creation_generation": 1}, headers=self.headers,
        )
        self.assertEqual((blocked.status_code, blocked.json()["error"]["code"]), (409, "task_creation_pending"))

    def test_exhausted_creation_generation_refuses_new_tasks_but_replays_exact_key(self):
        created = self.client.post(self.path, json=self.body(), headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        task_id = created.json()["task_id"]
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge", headers=self.headers,
            json={"task_id": task_id, "generation": 0},
        ).status_code, 200)
        with self.database.connect() as connection:
            connection.execute("UPDATE sessions SET task_creation_generation = ? WHERE token_hash = ?",
                               (MAX_CREATION_GENERATION, self.web_principal))
            connection.execute("UPDATE production_tasks SET creation_generation = ? WHERE task_id = ?",
                               (MAX_CREATION_GENERATION, task_id))
        body = {**self.body(), "creation_generation": MAX_CREATION_GENERATION}
        replay = self.client.post(self.path, json=body, headers=self.headers)
        self.assertEqual((replay.status_code, replay.json()["task_id"]), (200, task_id))
        refused = self.client.post(
            self.path, json={**body, "idempotency_key": "generation-capacity-key"}, headers=self.headers,
        )
        self.assertEqual((refused.status_code, refused.json()["error"]["code"]), (409, "task_creation_capacity"))

    def test_existing_pending_task_can_be_acknowledged_at_exhausted_generation(self):
        created = self.client.post(self.path, json=self.body(), headers=self.headers)
        task_id = created.json()["task_id"]
        with self.database.connect() as connection:
            connection.execute("UPDATE sessions SET task_creation_generation = ? WHERE token_hash = ?",
                               (MAX_CREATION_GENERATION, self.web_principal))
            connection.execute("UPDATE production_tasks SET creation_generation = ? WHERE task_id = ?",
                               (MAX_CREATION_GENERATION, task_id))
        acknowledgment = {"task_id": task_id, "generation": MAX_CREATION_GENERATION}
        for _ in range(2):
            response = self.client.post(
                "/api/v1/production-task-creation/acknowledge", json=acknowledgment, headers=self.headers,
            )
            self.assertEqual((response.status_code, response.json()["generation"]), (200, MAX_CREATION_GENERATION))
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json(),
                         {"generation": MAX_CREATION_GENERATION, "pending": None})
        refused = self.client.post(
            self.path, json={**self.body("no-capacity-key"), "creation_generation": MAX_CREATION_GENERATION},
            headers=self.headers,
        )
        self.assertEqual((refused.status_code, refused.json()["error"]["code"]), (409, "task_creation_capacity"))

    def test_exhausted_generation_acknowledges_legacy_backlog_without_clearing_next(self):
        tasks = [self.create("legacy-capacity-1"), self.create("legacy-capacity-2")]
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE production_tasks SET creation_legacy = 1, creation_generation = NULL, "
                "creation_acknowledged_at = NULL WHERE task_id IN (?, ?)", tasks,
            )
            connection.execute("UPDATE sessions SET task_creation_generation = ? WHERE token_hash = ?",
                               (MAX_CREATION_GENERATION, self.web_principal))
        first = self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"]
        ack = {"task_id": first, "generation": MAX_CREATION_GENERATION}
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge", json=ack, headers=self.headers,
        ).status_code, 200)
        second = self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"]
        self.assertEqual({first, second}, set(tasks))
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge", json=ack, headers=self.headers,
        ).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/production-task-creation").json()["pending"]["task_id"], second)
        self.assertEqual(self.client.post(
            "/api/v1/production-task-creation/acknowledge",
            json={"task_id": second, "generation": MAX_CREATION_GENERATION}, headers=self.headers,
        ).status_code, 200)
        self.assertIsNone(self.client.get("/api/v1/production-task-creation").json()["pending"])

    def test_corrupt_creation_recovery_fails_closed(self):
        response = self.client.post(self.path, json=self.body(), headers=self.headers)
        task_id = response.json()["task_id"]
        self.sql("UPDATE production_tasks SET goal = ? WHERE task_id = ?", ("tampered", task_id))
        refused = self.client.get("/api/v1/production-task-creation")
        self.assertEqual((refused.status_code, refused.json()["error"]["code"]),
                         (409, "task_creation_record_invalid"))
        ack = self.client.post("/api/v1/production-task-creation/acknowledge", headers=self.headers,
                               json={"task_id": task_id, "generation": 0})
        self.assertEqual(ack.status_code, 409)

    def wait_state(self, task_id, states):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = self.client.get(f"{self.path}/{task_id}")
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            if body["state"] in states:
                return body
            time.sleep(0.02)
        self.fail(f"Task did not reach {states}: {body['state']}")

    def prepare_api(self, task_id):
        path = f"{self.path}/{task_id}/prepare"
        request = {"idempotency_key": "api-prepare-0001"}
        self.assertEqual(self.client.post(path, json=request, headers=self.headers).status_code, 202)
        return self.wait_state(task_id, {"awaiting_approval", "failed"})

    def approve_api(self, task_id, detail, approve=True):
        approval = detail["approval"]
        response = self.client.post(f"{self.path}/{task_id}/decision", headers=self.headers, json={
            "approval_id": approval["approval_id"], "expected_plan_digest": approval["plan_digest"],
            "approve": approve, "idempotency_key": "decision-" + task_id,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_auth_csrf_snapshot_and_idempotent_creation(self):
        self.assertEqual(TestClient(self.app).post(self.path, json=self.body(), headers=self.headers).status_code, 401)
        self.assertEqual(self.client.post(self.path, json=self.body(), headers={
            "Origin": ORIGIN, "X-SynAI-Session-Binding": self.headers["X-SynAI-Session-Binding"],
        }).status_code, 403)
        self.assertEqual(self.client.post(self.path, json=self.body(), headers={**self.headers, "Origin": "https://evil.invalid"}).status_code, 403)
        task_id = self.create_api()
        self.assertEqual(self.create_api(), task_id)
        self.assertEqual(self.client.post(self.path, json={**self.body(), "goal": "Changed"}, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.post(self.path, json={**self.body("bad-snapshot"), "snapshot_id": "f" * 32}, headers=self.headers).status_code, 404)
        other = self.registry.create_project("Other", "other-project-key")
        self.assertEqual(self.client.post(
            f"/api/v1/logical-projects/{other.project_id}/production-tasks",
            json=self.body("cross-project-key"), headers=self.headers,
        ).status_code, 404)
        self.assertEqual(self.client.post(
            self.path, json={**self.body("autonomous-key"), "autonomy_mode": "autonomous"}, headers=self.headers,
        ).status_code, 422)

    def test_creation_requires_the_current_session_binding(self):
        binding = self.headers["X-SynAI-Session-Binding"]
        session = self.client.get("/api/v1/auth/session")
        self.assertEqual(session.json()["session_binding"], binding)
        self.assertNotIn(self.client.cookies["synai_session"], session.text)
        self.assertNotIn(self.web_principal, session.text)
        csrf = self.client.post("/api/v1/auth/csrf", headers={"Origin": ORIGIN})
        self.assertEqual(csrf.json()["session_binding"], binding)
        self.headers["X-CSRF-Token"] = csrf.json()["csrf_token"]
        without_binding = TestClient(self.app, cookies=self.client.cookies)
        missing = without_binding.post(self.path, json=self.body(), headers={
            "Origin": ORIGIN, "X-CSRF-Token": self.headers["X-CSRF-Token"],
        })
        self.assertEqual(missing.status_code, 422, missing.text)
        for invalid in ("", "f" * 64, "Z" * 64):
            refused = self.client.post(
                self.path, json=self.body(), headers={**self.headers, "X-SynAI-Session-Binding": invalid},
            )
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertEqual(refused.json()["error"]["code"], "session_changed")
        other = TestClient(self.app)
        login = other.post("/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN})
        self.assertNotEqual(login.json()["session_binding"], binding)
        refused = other.post(self.path, json=self.body(), headers={
            "Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"], "X-SynAI-Session-Binding": binding,
        })
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self.client.get(self.path).json(), {"tasks": []})
        self.create_api()

    def test_complete_plan_approval_execution_and_replay(self):
        task_id = self.create_api()
        detail = self.prepare_api(task_id)
        self.assertEqual(detail["state"], "awaiting_approval", detail)
        self.assertEqual(self.approve_api(task_id, detail)["state"], "approved")
        execute = f"{self.path}/{task_id}/execute"
        body = {"idempotency_key": "api-execute-0001"}
        self.assertEqual(self.client.post(
            execute + "/reserve", json=self.reservation_body(task_id, body["idempotency_key"]), headers=self.headers,
        ).status_code, 200)
        first = self.client.post(execute, json=body, headers=self.headers)
        self.assertEqual(first.status_code, 202, first.text)
        final = self.wait_state(task_id, {"completed", "failed", "uncertain"})
        self.assertEqual(final["state"], "completed", final)
        self.assertEqual(final["result"]["verification"]["outcome"], "passed")
        count = len(self.broker.requests)
        replay = self.client.post(execute, json=body, headers=self.headers)
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertFalse(replay.json()["new_request"])
        self.assertEqual(self.client.post(
            execute, json={"idempotency_key": "different-execute-key"}, headers=self.headers,
        ).status_code, 409)
        self.assertEqual(self.client.get(f"{self.path}/{task_id}").json()["state"], "completed")
        self.assertEqual(len(self.broker.requests), count)

    def test_denial_and_cancellation(self):
        task_id = self.create_api()
        detail = self.prepare_api(task_id)
        self.assertEqual(self.approve_api(task_id, detail, False)["state"], "denied")
        self.assertEqual(self.client.post(
            f"{self.path}/{task_id}/execute", json={"idempotency_key": "api-execute-0001"}, headers=self.headers,
        ).status_code, 409)
        other = self.create_api("api-create-0002")
        cancel = f"{self.path}/{other}/cancel"
        request = {"idempotency_key": "api-cancel-0001"}
        self.assertEqual(self.client.post(cancel, json=request, headers=self.headers).json()["state"], "cancelled")
        self.assertFalse(self.client.post(cancel, json=request, headers=self.headers).json()["new_request"])
        self.assertEqual(self.broker.requests, [])

    def test_committed_unscheduled_commands_recover_without_broker_replay(self):
        task_id = self.create()
        self.tasks.request_command(task_id, self.web_principal, "prepare", "recover-prepare-0001")
        self.assertEqual(self.client.get("/api/v1/production-tasks/capability").status_code, 200)
        pending = self.wait_state(task_id, {"awaiting_approval", "failed"})
        self.assertEqual(pending["state"], "awaiting_approval", pending)
        self.approve_api(task_id, pending)
        self.reserve_command(task_id, "recover-execute-0001")
        self.tasks.request_command(task_id, self.web_principal, "execute", "recover-execute-0001")
        self.client.portal.call(self.controller._recover)
        final = self.wait_state(task_id, {"completed", "failed", "uncertain"})
        self.assertEqual(final["state"], "completed", final)
        count = len(self.broker.requests)
        self.client.portal.call(self.controller._recover)
        self.assertEqual(len(self.broker.requests), count)

    def test_recovery_serializes_pending_preparations(self):
        first = self.create("queued-task-0001")
        second = self.create("queued-task-0002")
        self.tasks.request_command(first, self.web_principal, "prepare", "queued-prepare-0001")
        self.tasks.request_command(second, self.web_principal, "prepare", "queued-prepare-0002")
        lock = threading.Lock()
        original = self.worker.run

        def single_flight(*args, **kwargs):
            if not lock.acquire(blocking=False):
                raise WorkerError("worker_busy")
            try:
                time.sleep(0.02)
                return original(*args, **kwargs)
            finally:
                lock.release()

        self.worker.run = single_flight
        self.assertEqual(self.client.get("/api/v1/production-tasks/capability").status_code, 200)
        for task_id in (first, second):
            detail = self.wait_state(task_id, {"awaiting_approval", "failed"})
            self.assertEqual(detail["state"], "awaiting_approval", detail)

    def test_cancellation_record_atomically_revokes_pending_approval(self):
        task_id = self.create_api()
        detail = self.prepare_api(task_id)
        self.tasks.request_command(task_id, self.web_principal, "cancel", "atomic-cancel-0001")
        self.assertEqual(self.tasks.task(task_id)["state"], "cancelled")
        approval = detail["approval"]
        response = self.client.post(f"{self.path}/{task_id}/decision", headers=self.headers, json={
            "approval_id": approval["approval_id"], "expected_plan_digest": approval["plan_digest"],
            "approve": True, "idempotency_key": "late-approval-0001",
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.broker.requests, [])

    def test_cancelled_queued_preparation_never_starts_after_recovery(self):
        task_id = self.create_api()
        self.tasks.request_command(task_id, self.web_principal, "prepare", "queued-prepare-cancel")
        self.tasks.request_command(task_id, self.web_principal, "cancel", "queued-cancel-0001")
        self.assertEqual(self.tasks.task(task_id)["state"], "cancelled")
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        self.assertEqual(self.broker.requests, [])

    def test_cancelled_queued_execution_never_dispatches_after_recovery(self):
        task_id = self.create_api()
        detail = self.prepare_api(task_id)
        self.approve_api(task_id, detail)
        self.reserve_command(task_id, "queued-execute-cancel")
        self.tasks.request_command(task_id, self.web_principal, "execute", "queued-execute-cancel")
        self.tasks.request_command(task_id, self.web_principal, "cancel", "queued-cancel-execute")
        self.assertEqual(self.tasks.task(task_id)["state"], "cancelled")
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())

    def test_restart_settles_legacy_queued_cancellation_only_without_owner_acquisition(self):
        task_id = self.create_api()
        self.tasks.request_command(task_id, self.web_principal, "prepare", "legacy-queued-prepare")
        with self.tasks.transaction() as connection:
            row = self.tasks._task(connection, task_id)
            version = row["state_version"] + 1
            timestamp = int(time.time())
            connection.execute(
                "UPDATE production_tasks SET state_version = ?, revoked_at = ?, updated_at = ? WHERE task_id = ?",
                (version, timestamp, timestamp, task_id),
            )
            self.tasks._event(
                connection, task_id, version, row["state"], row["state"], row["owner_generation"],
                {"command": "cancel", "key_digest": "a" * 64}, timestamp,
                event_key=f"task-command:{task_id}:cancel",
            )
        self.client.portal.call(self.controller._recover)
        self.assertEqual(self.tasks.task(task_id)["state"], "cancelled")
        self.assertNotIn(task_id, self.controller.running)
        self.assertEqual(self.broker.requests, [])

    def test_interrupted_cancellation_remains_pending_without_worker_proof(self):
        task_id = self.create_api()
        self.tasks.request_command(task_id, self.web_principal, "prepare", "pending-prepare-0001")
        owner = self.tasks.acquire_owner(task_id, "07" * 16)
        self.tasks.request_command(task_id, self.web_principal, "cancel", "pending-cancel-0001")
        self.tasks.release_owner(owner)
        self.client.portal.call(self.controller._recover)
        pending = self.client.get(f"{self.path}/{task_id}").json()
        self.assertEqual(pending["state"], "created")
        self.assertTrue(pending["cancellation_requested"])
        self.assertEqual(self.broker.requests, [])

    def test_cancel_after_expired_owner_recovery_does_not_claim_worker_exit(self):
        task_id = self.create_api()
        self.tasks.request_command(task_id, self.web_principal, "prepare", "stale-prepare-0001")
        owner = self.tasks.acquire_owner(task_id, "08" * 16)
        self.tasks.recover_after_restart(now=int(time.time()) + self.tasks.owner_ttl_seconds + 1)
        self.client.portal.call(self.controller._recover)
        self.assertNotIn(task_id, self.controller.running)
        self.tasks.request_command(task_id, self.web_principal, "cancel", "stale-cancel-0001")
        detail = self.client.get(f"{self.path}/{task_id}").json()
        self.assertTrue(detail["cancellation_requested"])
        self.assertNotEqual(detail["state"], "cancelled")
        self.assertEqual(detail["failure_code"], "worker_cleanup_unresolved")
        self.assertIsNone(self.tasks.task(task_id)["owner_id"])
        self.assertNotEqual(self.tasks.task(task_id)["owner_generation"], owner.generation)

    def test_all_mutations_require_session_origin_and_csrf(self):
        task_id = self.create_api()
        other = self.registry.create_project("Other", "other-project-key")
        unbound = TestClient(self.app)
        unbound.cookies.set("synai_session", self.client.cookies["synai_session"])
        for action in ("prepare", "decision", "execute/reserve", "execute", "cancel"):
            with self.subTest(action=action):
                path = f"{self.path}/{task_id}/{action}"
                body = {"idempotency_key": f"auth-{action.replace('/', '-')}-key"}
                if action == "execute/reserve":
                    body["expected_state_version"] = self.tasks.task(task_id)["state_version"]
                if action == "decision":
                    body.update(approval_id="a" * 32, expected_plan_digest="b" * 64, approve=True)
                self.assertEqual(TestClient(self.app).post(path, json=body, headers=self.headers).status_code, 401)
                self.assertEqual(self.client.post(path, json=body, headers={"Origin": ORIGIN}).status_code, 403)
                self.assertEqual(self.client.post(
                    path, json=body, headers={**self.headers, "Origin": "https://evil.invalid"},
                ).status_code, 403)
                self.assertEqual(unbound.post(path, json=body, headers={
                    "Origin": ORIGIN, "X-CSRF-Token": self.headers["X-CSRF-Token"],
                }).status_code, 422)
                stale = self.client.post(path, json=body, headers={
                    **self.headers, "X-SynAI-Session-Binding": "f" * 64,
                })
                self.assertEqual((stale.status_code, stale.json()["error"]["code"]), (409, "session_changed"))
                foreign = f"/api/v1/logical-projects/{other.project_id}/production-tasks/{task_id}/{action}"
                self.assertEqual(self.client.post(foreign, json=body, headers=self.headers).status_code, 404)
        self.assertEqual(self.broker.requests, [])

    def test_unresolved_preadmission_worker_does_not_report_terminal_state(self):
        started = threading.Event()

        def unresolved(*args, cancellation=None, **kwargs):
            started.set()
            if cancellation is None or not cancellation.wait(5):
                raise WorkerError("worker_timeout")
            raise WorkerError("worker_cleanup_unresolved")

        self.worker.run = unresolved
        task_id = self.create_api()
        self.client.post(f"{self.path}/{task_id}/prepare", json={"idempotency_key": "unresolved-prepare"}, headers=self.headers)
        self.assertTrue(started.wait(5))
        self.client.post(f"{self.path}/{task_id}/cancel", json={"idempotency_key": "unresolved-cancel"}, headers=self.headers)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            detail = self.client.get(f"{self.path}/{task_id}").json()
            if detail["failure_code"] == "worker_cleanup_unresolved":
                break
            time.sleep(0.02)
        self.assertEqual(detail["failure_code"], "worker_cleanup_unresolved")
        self.assertNotIn(detail["state"], {"cancelled", "failed", "completed"})
        self.assertTrue(detail["cancellation_requested"])

    def test_expired_worker_owner_still_records_unresolved_cleanup(self):
        started = threading.Event()
        release = threading.Event()

        def unresolved(*args, **kwargs):
            started.set()
            release.wait(5)
            raise WorkerError("worker_cleanup_unresolved")

        self.worker.run = unresolved
        self.addCleanup(release.set)
        task_id = self.create_api()
        self.client.post(f"{self.path}/{task_id}/prepare", json={"idempotency_key": "expired-prepare"}, headers=self.headers)
        self.assertTrue(started.wait(5))
        self.sql("UPDATE production_tasks SET owner_expires_at = ? WHERE task_id = ?", (int(time.time()) - 1, task_id))
        release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            detail = self.client.get(f"{self.path}/{task_id}").json()
            if detail["failure_code"] == "worker_cleanup_unresolved":
                break
            time.sleep(0.02)
        self.assertEqual(detail["failure_code"], "worker_cleanup_unresolved")
        self.assertNotIn(detail["state"], {"cancelled", "failed", "completed"})
        self.client.post(f"{self.path}/{task_id}/cancel", json={"idempotency_key": "expired-cancel"}, headers=self.headers)
        self.assertNotEqual(self.client.get(f"{self.path}/{task_id}").json()["state"], "cancelled")
        with self.assertRaises(DistributedError) as refused:
            self.tasks.acquire_owner(task_id, "09" * 16)
        self.assertEqual(refused.exception.code, "worker_cleanup_unresolved")

    def test_blocked_worker_does_not_block_cancellation_request(self):
        started = threading.Event()
        release = threading.Event()
        original = self.worker.run

        def wait_for_cancel(*args, cancellation=None, **kwargs):
            started.set()
            if cancellation is None or not cancellation.wait(5):
                raise WorkerError("worker_timeout")
            if not release.wait(5):
                raise WorkerError("worker_cleanup_unresolved")
            raise WorkerError("worker_cancelled")

        self.worker.run = wait_for_cancel
        self.addCleanup(release.set)
        self.addCleanup(setattr, self.worker, "run", original)
        task_id = self.create_api()
        self.assertEqual(self.client.post(
            f"{self.path}/{task_id}/prepare", json={"idempotency_key": "worker-prepare-0001"}, headers=self.headers,
        ).status_code, 202)
        self.assertTrue(started.wait(5))
        response = self.client.post(
            f"{self.path}/{task_id}/cancel", json={"idempotency_key": "worker-cancel-0001"}, headers=self.headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        pending = self.client.get(f"{self.path}/{task_id}").json()
        self.assertTrue(pending["cancellation_requested"])
        self.assertNotEqual(pending["state"], "cancelled")
        release.set()
        self.assertEqual(self.wait_state(task_id, {"cancelled", "failed"})["state"], "cancelled")
        self.assertEqual(self.broker.requests, [])

    def test_unresolved_worker_shutdown_retains_service_ownership(self):
        self.assertEqual(self.client.get("/api/v1/production-tasks/capability").status_code, 200)
        def unresolved():
            raise WorkerError("worker_cleanup_unresolved")
        self.worker.close = unresolved
        with self.assertRaises(WorkerError):
            self.client.portal.call(self.app.state.services.close)
        self.assertIsNotNone(self.app.state.services.ownership._descriptor)
        self.worker.close = lambda: None

    def test_provider_failure_cleans_up_and_broker_timeout_is_uncertain(self):
        task_id = self.create_api()
        detail = self.prepare_api(task_id)
        self.approve_api(task_id, detail)
        def fail_provider():
            raise ProviderError("private provider details")
        self.provider.on_step = fail_provider
        self.client.post(f"{self.path}/{task_id}/execute/reserve", json=self.reservation_body(task_id, "api-execute-0001"), headers=self.headers)
        self.client.post(f"{self.path}/{task_id}/execute", json={"idempotency_key": "api-execute-0001"}, headers=self.headers)
        failed = self.wait_state(task_id, {"failed", "uncertain"})
        self.assertEqual((failed["state"], failed["failure_code"]), ("failed", "model_provider_failed"))
        self.assertIsNone(self.slot_holder())
        self.assertNotIn("private provider details", json.dumps(failed))

        self.provider.on_step = None
        other = self.create_api("api-create-0002")
        pending = self.prepare_api(other)
        self.approve_api(other, pending)
        self.adapter.operation_timeout = 0.1
        self.broker.faults = {"start": "hang"}
        self.client.post(f"{self.path}/{other}/execute/reserve", json=self.reservation_body(other, "api-execute-0002"), headers=self.headers)
        self.client.post(f"{self.path}/{other}/execute", json={"idempotency_key": "api-execute-0002"}, headers=self.headers)
        uncertain = self.wait_state(other, {"failed", "uncertain"})
        self.assertEqual(uncertain["state"], "uncertain")
        self.assertIsNone(uncertain["result"])
        self.assertEqual(self.slot_holder(), other)
        self.app.state.services.task_reconciliation = TaskReconciliationService(
            self.tasks, self.authority, DisabledBrokerTransport(), broker_identity=None,
        )
        inspect = self.client.get(
            f"/api/v1/operator/production-tasks/{other}/reconciliation?project_id={self.project_id}"
        ).json()
        self.assertTrue(inspect["holds_execution_slot"])
        self.assertIn("allocation_removal_unproven", inspect["remaining_uncertainty"])

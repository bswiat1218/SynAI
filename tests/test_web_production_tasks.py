from __future__ import annotations

import hashlib
import json
import threading
import time

from fastapi.testclient import TestClient

from synai.web.app import create_app
from synai.web.broker_adapter import DisabledBrokerTransport
from synai.web.config import WebConfig
from synai.web.distributed import DistributedError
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
        body = {"snapshot_id": self.status["snapshot_id"], "target_id": TARGET_ID, "goal": "Fix add", "idempotency_key": "creation-key-0001"}
        self.assertEqual(self.client.post(path, headers=self.headers, json=body).status_code, 503)
        self.assertEqual(self.client.get(path).json(), {"tasks": []})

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

    def body(self, key="api-create-0001"):
        return {
            "snapshot_id": self.status["snapshot_id"], "target_id": TARGET_ID,
            "goal": "Fix add so that it returns the sum.", "idempotency_key": key,
        }

    def create_api(self, key="api-create-0001"):
        response = self.client.post(self.path, json=self.body(key), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["task_id"]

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
        for action in ("prepare", "decision", "execute", "cancel"):
            with self.subTest(action=action):
                path = f"{self.path}/{task_id}/{action}"
                body = {"idempotency_key": f"auth-{action}-key"}
                if action == "decision":
                    body.update(approval_id="a" * 32, expected_plan_digest="b" * 64, approve=True)
                self.assertEqual(TestClient(self.app).post(path, json=body, headers=self.headers).status_code, 401)
                self.assertEqual(self.client.post(path, json=body, headers={"Origin": ORIGIN}).status_code, 403)
                self.assertEqual(self.client.post(
                    path, json=body, headers={**self.headers, "Origin": "https://evil.invalid"},
                ).status_code, 403)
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
        self.client.post(f"{self.path}/{other}/execute", json={"idempotency_key": "api-execute-0002"}, headers=self.headers)
        uncertain = self.wait_state(other, {"failed", "uncertain"})
        self.assertEqual(uncertain["state"], "uncertain")
        self.assertIsNone(uncertain["result"])
        self.assertEqual(self.slot_holder(), other)
        self.app.state.services.task_reconciliation = TaskReconciliationService(
            self.tasks, self.authority, DisabledBrokerTransport(), broker_identity=None,
        )
        inspect = self.client.get(f"/api/v1/operator/production-tasks/{other}/reconciliation").json()
        self.assertTrue(inspect["holds_execution_slot"])
        self.assertIn("allocation_removal_unproven", inspect["remaining_uncertainty"])

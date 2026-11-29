from __future__ import annotations

from fastapi.testclient import TestClient

from synai.web.app import create_app
from synai.web.config import WebConfig
from tests.test_production_tasks import ProductionTaskHarness
from tests.test_web_distributed import ORIGIN, PASSWORD, _Provider


class ProductionTaskReadRoutesTests(ProductionTaskHarness):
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
        self.headers = {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}
        self.web_principal = self.app.state.services.auth.session(
            self.client.cookies["synai_session"],
        ).token_hash

    def test_capability_is_authenticated_and_execution_is_not_exposed(self) -> None:
        path = "/api/v1/production-tasks/capability"
        self.assertEqual(TestClient(self.app).get(path).status_code, 401)
        response = self.client.get(path)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {
            "schema_version": 1, "admission_available": False, "execution_available": False,
            "reason": "production_broker_not_qualified",
        })
        path = f"/api/v1/logical-projects/{self.project_id}/production-tasks"
        self.assertEqual(self.client.post(path, headers=self.headers, json={}).status_code, 405)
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
        self.assertEqual(other.post(
            "/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN},
        ).status_code, 200)
        self.assertEqual(other.get(path).json(), {"tasks": []})

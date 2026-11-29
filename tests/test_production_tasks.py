"""Phase 13F-B production task authorization, lifecycle and Core-to-Broker adapter tests.

Execution uses ``tests.broker_double.FakeBroker``, which drives the real Core
``CoreBrokerAuthority`` claim/lease/result callbacks. Passing these tests is protocol
integration evidence only; it is not production sandbox or host evidence.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import threading
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from synai.coding_agent.policies import AutonomyPolicy, AutonomyPolicyConfig
from synai.coding_agent.reviewer import ReviewEngine
from synai.intelligence import worker_entry
from synai.intelligence.worker_protocol import VERSION, WorkerError, authority as worker_authority
from synai.models import ChatEvent, ModelInfo
from synai.web.broker_adapter import (
    BrokerExecutionAdapter,
    BrokerRefused,
    BrokerToolAdapter,
    BrokerTransportRejected,
    DisabledBrokerTransport,
    UnsupportedOperation,
)
from synai.web.broker_authority import CoreBrokerAuthority
from synai.web.distributed import DistributedError
from synai.web.task_authority import (
    CLEANUP_GRACE_SECONDS,
    ExecutionTarget,
    ProductionTaskAuthority,
    TaskOwner,
    build_scope,
)
from synai.web.task_lifecycle import ProductionTaskRunner, RunnerLimits, WorkerRepository, discover_checks
from tests import test_web_distributed
from tests.broker_double import FakeBroker

TARGET_ID = "ab" * 16
IMAGE = "cd" * 32
SOURCE = b"def add(a, b):\n    return a - b\n"
TESTS = (
    b"import unittest\nfrom app.calc import add\n\n\nclass T(unittest.TestCase):\n"
    b"    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
)
PLANNER_PREFIX = "You create an inspectable"
STEP_PREFIX = "You execute one approved"
REPAIR_PREFIX = "Repair the failing"
REVIEW_PREFIX = "Review the supplied"


def call(name, **arguments):
    return {"function": {"name": name, "arguments": arguments}}


def default_plan(paths=("app/calc.py",), operations=("read", "modify")):
    return {
        "goal": "Fix add",
        "assumptions": [], "uncertainties": [], "completion_criteria": ["add returns a sum"],
        "verification_intent": [],
        "steps": [{
            "id": "step-1", "description": "Fix the add implementation", "purpose": "Correct addition",
            "depends_on": [], "paths": list(paths), "symbols": [], "operations": list(operations),
            "expected_outcome": "add returns the sum", "verification_criteria": ["tests pass"],
            "verification_intents": ["relevant_tests"],
        }],
    }


class ScriptedProvider:
    base_url = "http://127.0.0.1:11434"

    def __init__(self) -> None:
        self.models = {"coder": True}
        self.plan: object = default_plan()
        self.implementation: list[list[dict]] = [
            [call("read_file", path="app/calc.py")],
            [call("patch_file", path="app/calc.py", old="a - b", new="a + b")],
        ]
        self.repairs: list[list[dict]] = []
        self.review = {"summary": "Change is correct.", "findings": []}
        self.on_step = None
        self.step_delay = 0.0
        self.prompts: list[tuple[str, list]] = []

    async def list_models(self):
        return [ModelInfo(name) for name in sorted(self.models)]

    async def capabilities(self, name):
        return ModelInfo(name, tools=self.models[name], chat=True)

    async def chat(self, model, messages, tools):
        system = messages[0].content
        self.prompts.append((system[:40], [tool["function"]["name"] for tool in tools]))
        if system.startswith(PLANNER_PREFIX):
            yield ChatEvent(content=self.plan if isinstance(self.plan, str) else json.dumps(self.plan), done=True)
        elif system.startswith(STEP_PREFIX) or system.startswith(REPAIR_PREFIX):
            if self.on_step is not None:
                self.on_step()
            if self.step_delay:
                await asyncio.sleep(self.step_delay)
            queue = self.implementation if system.startswith(STEP_PREFIX) else self.repairs
            yield ChatEvent(content="done", tool_calls=queue.pop(0) if queue else [], done=True)
        elif system.startswith(REVIEW_PREFIX):
            yield ChatEvent(content=json.dumps(self.review), done=True)
        else:
            raise AssertionError(f"Unexpected prompt: {system[:60]}")


class InProcessWorker:
    """Test double executing the worker request handler without process isolation.

    It accepts only the same request envelope as ``SnapshotWorker.run``; the real
    supervised worker is exercised separately below.
    """

    def __init__(self, store) -> None:
        self.store = store
        self.calls: list[str] = []
        self.fail: tuple[str, str] | None = None

    def run(self, project_id, snapshot_id, manifest_digest, kind, payload, *, cancellation=None):
        self.calls.append(kind)
        if cancellation is not None and cancellation.is_set():
            raise WorkerError("cancelled")
        if self.fail and self.fail[0] in {kind, "*"}:
            raise WorkerError(self.fail[1])
        return worker_entry.execute({
            "version": VERSION, "authority": worker_authority(project_id, snapshot_id, manifest_digest),
            "kind": kind, "payload": payload, "data_root": self.store.database.storage.root,
            "snapshot_limits": asdict(self.store.limits),
        })


def unittest_verifier(files, argv):
    if argv[:3] == ["python3", "-m", "compileall"]:
        return 0, "", ""
    if b"a + b" in files.get("app/calc.py", b""):
        return 0, "Ran 1 test\n\nOK\n", ""
    return 1, "", "FAIL: test_add (test_calc.T.test_add)\nAssertionError: -1 != 3\n"


class ProductionTaskHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.foundation = test_web_distributed.DistributedFoundationTests()
        self.foundation.setUp()
        self.addCleanup(self.foundation.doCleanups)
        self.database = self.foundation.database
        self.store = self.foundation.snapshots
        self.registry = self.foundation.registry
        self.project_id = str(self.foundation.project.project_id)
        self.binding_id = str(self.foundation.binding.binding_id)
        self.status = self.snapshot({"app/calc.py": SOURCE, "tests/test_calc.py": TESTS})
        self.web_principal = secrets.token_hex(32)
        self.target = ExecutionTarget(TARGET_ID, IMAGE, "python-dev", "small")
        self.tasks = ProductionTaskAuthority(
            self.database, policy=AutonomyPolicy(), targets={TARGET_ID: self.target},
        )
        signing = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption(),
        )
        self.authority = CoreBrokerAuthority(
            self.database, self.store, signing, deployment_id="ef" * 16, production_authority=self.tasks,
        )
        self.broker = FakeBroker(self.authority)
        self.broker.verifier = unittest_verifier
        self.adapter = BrokerExecutionAdapter(self.tasks, self.authority, self.broker, operation_timeout=5)
        self.worker = InProcessWorker(self.store)
        self.provider = ScriptedProvider()
        self.runner = self.make_runner()

    def make_runner(self, **overrides):
        options = {"requested_model": "coder", "owner_id": "01" * 16}
        options.update(overrides)
        return ProductionTaskRunner(self.tasks, self.adapter, self.worker, self.store, self.provider, **options)

    def snapshot(self, files, project_id=None, binding_id=None):
        entries = [
            {"path": path, "file_type": "regular", "size_bytes": len(data),
             "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in sorted(files.items())
        ]
        upload = self.store.begin(
            self.foundation.principal, project_id or self.project_id, binding_id or self.binding_id, entries,
        )
        for index, (_, data) in enumerate(sorted(files.items())):
            self.store.accept_chunk(self.foundation.principal, upload["upload_id"], index, 0, data)
        return self.store.commit(self.foundation.principal, upload["upload_id"])

    def create(self, key="create-key-0001", snapshot=None, **overrides):
        status = snapshot or self.status
        arguments = {
            "principal_token_hash": self.web_principal, "project_id": str(status["project_id"]),
            "snapshot_id": str(status["snapshot_id"]), "goal": "Fix add so that it returns the sum.",
            "autonomy_mode": "supervised", "target_id": TARGET_ID, "idempotency_key": key,
        }
        arguments.update(overrides)
        return self.tasks.create_task(**arguments)

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def prepared(self, key="create-key-0001", snapshot=None):
        task_id = self.create(key, snapshot)
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual(report["state"], "awaiting_approval", report)
        return task_id, report["approval"]

    def approved(self, key="create-key-0001", snapshot=None):
        task_id, approval = self.prepared(key, snapshot)
        decision = self.tasks.decide_approval(
            task_id, approval["approval_id"], principal_token_hash=self.web_principal, approve=True,
            expected_plan_digest=approval["plan_digest"], decision_key="decide-" + key,
        )
        self.assertEqual(decision, "approved")
        return task_id, approval

    def claim_states(self, task_id):
        with self.database.connect() as connection:
            return [row[0] for row in connection.execute(
                "SELECT state FROM broker_claims WHERE task_id = ? ORDER BY issued_at, rowid", (task_id,),
            )]

    def slot_holder(self):
        with self.database.connect() as connection:
            row = connection.execute("SELECT task_id FROM production_execution_slot WHERE slot = 1").fetchone()
        return None if row is None else row[0]

    def sql(self, statement, parameters=()):
        with self.database.connect() as connection:
            connection.execute(statement, parameters)
            connection.commit()


class AuthorizationTests(ProductionTaskHarness):
    def test_unresolved_worker_blocks_cancellation_and_approval_terminal_states(self):
        task_id, approval = self.prepared()
        owner = self.tasks.acquire_owner(task_id, "0a" * 16)
        self.tasks.mark_pre_admission_worker_unresolved(owner)
        self.tasks.release_owner(owner)
        self.tasks.request_command(task_id, self.web_principal, "cancel", "unresolved-cancel-key")
        self.assertEqual(self.tasks.task(task_id)["state"], "awaiting_approval")
        for approve in (True, False):
            with self.assertRaises(DistributedError) as refused:
                self.tasks.decide_approval(
                    task_id, approval["approval_id"], principal_token_hash=self.web_principal,
                    approve=approve, expected_plan_digest=approval["plan_digest"], decision_key="blocked-decision-key",
                )
            self.assertEqual(refused.exception.code, "worker_cleanup_unresolved")
        self.tasks.revoke_task(task_id)
        self.assertEqual(self.tasks.task(task_id)["state"], "awaiting_approval")

    def test_creation_is_idempotent_bound_and_supervised_only(self):
        task_id = self.create()
        self.assertEqual(self.create(), task_id)
        with self.assertRaises(DistributedError) as conflict:
            self.create(goal="A different goal")
        self.assertEqual(conflict.exception.code, "idempotency_conflict")
        for mode in ("agent", "autonomous"):
            with self.assertRaises(DistributedError) as refused:
                self.create(key=f"mode-key-{mode}", autonomy_mode=mode)
            self.assertEqual(refused.exception.code, "autonomy_mode_unsupported")
        with self.assertRaises(DistributedError) as unknown:
            self.create(key="target-key-01", target_id="99" * 16)
        self.assertEqual(unknown.exception.code, "execution_target_unknown")
        task = self.tasks.task(task_id)
        self.assertEqual(task["state"], "created")
        self.assertEqual(task["manifest_digest"], self.status["manifest_digest"])
        self.assertEqual((task["device_id"], task["binding_id"]), (self.foundation.device_id, self.binding_id))
        self.assertEqual((task["target_id"], task["image_digest"], task["resource_profile"]), (TARGET_ID, IMAGE, "small"))
        self.assertNotIn(self.web_principal, json.dumps(task))

    def test_project_task_capacity_refuses_new_tasks_but_allows_creation_replay(self):
        task_id = self.create()
        other_ids = [f"{number:032x}" for number in range(1, 257) if f"{number:032x}" != task_id][:255]
        with self.database.connect() as connection:
            connection.executemany(
                "INSERT INTO distributed_tasks(task_id, schema_version, project_id, snapshot_id, device_id, binding_id, "
                "state, execution_target, required_capabilities_json, execution_claim, fencing_generation, "
                "approval_reference, result_reference, error_reference, created_at, updated_at) "
                "SELECT ?, schema_version, project_id, snapshot_id, device_id, binding_id, state, execution_target, "
                "required_capabilities_json, execution_claim, fencing_generation, approval_reference, result_reference, "
                "error_reference, created_at, updated_at FROM distributed_tasks WHERE task_id = ?",
                [(other_id, task_id) for other_id in other_ids],
            )
            connection.commit()
        with self.assertRaises(DistributedError) as refused:
            self.create(key="capacity-creation-key")
        self.assertEqual(refused.exception.code, "task_capacity")
        self.assertEqual(self.create(), task_id)

    def test_cross_project_snapshot_cannot_be_bound(self):
        other = self.registry.create_project("Other project", "project-key-000002")
        with self.assertRaises(DistributedError) as refused:
            self.create(project_id=str(other.project_id))
        self.assertEqual(refused.exception.code, "snapshot_not_found")

    def test_prepare_binds_snapshot_plans_and_requests_exact_scope(self):
        task_id, approval = self.prepared()
        self.assertEqual(self.worker.calls[:2], ["verify", "context"])
        self.assertEqual(approval["scope"]["paths"], {"app/calc.py": ["patch_file", "write_file"]})
        self.assertEqual(
            [check["check_id"] for check in approval["scope"]["checks"]], ["check-python-syntax", "check-unittest"],
        )
        self.assertNotIn("command", approval["scope"]["kinds"])
        states = [event["to_state"] for event in self.tasks.events(task_id)]
        self.assertEqual(states, ["created", "snapshot_bound", "context_ready", "planned", "awaiting_approval"])
        # Restarting the preparation is idempotent and does not create another approval.
        again = self.run_async(self.runner.prepare(task_id))
        self.assertEqual(again["approval"]["approval_id"], approval["approval_id"])
        self.assertEqual(len(self.tasks.task(task_id)["approvals"]), 1)

    def test_context_worker_failure_and_cancellation_fail_closed(self):
        self.worker.fail = ("context", "context_timeout")
        task_id = self.create()
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "context_worker_failed"))
        self.worker.fail = None
        cancelled = threading.Event()
        cancelled.set()
        other = self.create("create-key-0002")
        report = self.run_async(self.runner.prepare(other, cancellation=cancelled))
        self.assertEqual(report["state"], "cancelled")
        self.assertEqual(self.broker.requests, [])

    def test_invalid_plans_fail_before_approval(self):
        for index, plan in enumerate((
            "not json",
            default_plan(paths=("../escape.py",)),
            default_plan(paths=("app/missing.py",), operations=("modify",)),
        )):
            self.provider.plan = plan
            task_id = self.create(f"invalid-plan-{index:02d}")
            report = self.run_async(self.runner.prepare(task_id))
            self.assertEqual((report["state"], report["failure_code"]), ("failed", "plan_invalid"), plan)
            self.assertEqual(self.tasks.task(task_id)["approvals"], [])

    def test_scope_must_match_persisted_plan(self):
        task_id = self.create()
        owner = self.tasks.acquire_owner(task_id, "03" * 16)
        self.tasks.bind_snapshot(owner, {})
        self.tasks.record_context(owner, "0" * 64)
        plan = {**default_plan(), "plan_id": "4" * 32}
        self.tasks.record_plan(owner, plan, {"implementation": {"selected_model": "coder"}})
        manifest = ["app/calc.py", "tests/test_calc.py"]
        widened = build_scope(default_plan(operations=("modify", "delete")), manifest, [])
        with self.assertRaises(DistributedError) as refused:
            self.tasks.request_approval(owner, widened)
        self.assertEqual(refused.exception.code, "approval_scope_invalid")
        exact = build_scope(plan, manifest, discover_checks(frozenset(manifest)))
        self.assertEqual(self.tasks.request_approval(owner, exact)["scope"], exact)

    def test_denial_expiry_principal_and_presented_plan_binding(self):
        task_id, approval = self.prepared()
        common = {"approve": True, "expected_plan_digest": approval["plan_digest"], "decision_key": "decision-0001"}
        with self.assertRaises(DistributedError) as stranger:
            self.tasks.decide_approval(task_id, approval["approval_id"], principal_token_hash="9" * 64, **common)
        self.assertEqual(stranger.exception.code, "approval_principal_mismatch")
        with self.assertRaises(DistributedError) as mismatch:
            self.tasks.decide_approval(
                task_id, approval["approval_id"], principal_token_hash=self.web_principal,
                approve=True, expected_plan_digest="0" * 64, decision_key="decision-0002",
            )
        self.assertEqual(mismatch.exception.code, "approval_plan_mismatch")
        denied = self.tasks.decide_approval(
            task_id, approval["approval_id"], principal_token_hash=self.web_principal,
            approve=False, expected_plan_digest=approval["plan_digest"], decision_key="decision-0003",
        )
        self.assertEqual(denied, "denied")
        self.assertEqual(self.tasks.decide_approval(
            task_id, approval["approval_id"], principal_token_hash=self.web_principal,
            approve=False, expected_plan_digest=approval["plan_digest"], decision_key="decision-0003",
        ), "denied")
        for principal, digest, code in (
            ("9" * 64, approval["plan_digest"], "approval_principal_mismatch"),
            (self.web_principal, "0" * 64, "approval_plan_mismatch"),
        ):
            with self.assertRaises(DistributedError) as replay:
                self.tasks.decide_approval(
                    task_id, approval["approval_id"], principal_token_hash=principal,
                    approve=False, expected_plan_digest=digest, decision_key="decision-0003",
                )
            self.assertEqual(replay.exception.code, code)
        with self.assertRaises(DistributedError):
            self.run_async(self.runner.execute(task_id))
        self.assertEqual(self.tasks.task(task_id)["state"], "denied")

        expiring, pending = self.prepared("create-key-0002")
        result = self.tasks.decide_approval(
            expiring, pending["approval_id"], principal_token_hash=self.web_principal, approve=True,
            expected_plan_digest=pending["plan_digest"], decision_key="decision-0004",
            now=pending["expires_at"],
        )
        self.assertEqual(result, "expired")
        task = self.tasks.task(expiring)
        self.assertEqual((task["state"], task["failure_code"]), ("timed_out", "approval_expired"))
        self.assertEqual(self.broker.requests, [])

    def test_plan_change_after_approval_supersedes_the_approval(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        task = self.tasks.task(task_id)
        changed = {**json.loads(task["plan_json"]), "plan_id": "6" * 32}
        self.tasks.record_plan(owner, changed, json.loads(task["route_json"]))
        self.tasks.release_owner(owner)
        decisions = [item["decision"] for item in self.tasks.task(task_id)["approvals"]]
        self.assertEqual(decisions, ["superseded"])
        with self.assertRaises(DistributedError) as refused:
            self.run_async(self.runner.execute(task_id))
        self.assertEqual(refused.exception.code, "task_not_approved")
        self.assertEqual(self.broker.requests, [])

    def test_tampered_persisted_plan_cannot_be_admitted(self):
        task_id, _ = self.approved()
        task = self.tasks.task(task_id)
        tampered = json.loads(task["plan_json"])
        tampered["steps"][0]["paths"].append("tests/test_calc.py")
        self.sql("UPDATE production_tasks SET plan_json = ? WHERE task_id = ?", (json.dumps(tampered), task_id))
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_plan_tampered"))
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())

    def test_revocations_before_admission(self):
        cases = {
            "binding": lambda: self.registry.revoke_binding(self.project_id, self.binding_id),
            "device": lambda: self.registry.revoke_device(self.foundation.device_id),
        }
        for index, (name, revoke) in enumerate(cases.items()):
            with self.subTest(name=name):
                self.setUp()
                task_id, _ = self.approved(f"revoke-key-{index:02d}")
                revoke()
                report = self.run_async(self.runner.execute(task_id))
                self.assertEqual(report["state"], "failed")
                self.assertIn(report["failure_code"], {"task_binding_revoked", "task_device_revoked"})
                self.assertEqual(self.broker.requests, [])
        self.setUp()
        task_id, _ = self.approved("revoke-key-snapshot")
        self.assertGreater(self.store.expire(now=int(time.time()) + 10 ** 8), 0)
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_snapshot_unavailable"))
        self.assertEqual(self.broker.requests, [])
        self.setUp()
        task_id, _ = self.approved("revoke-key-task")
        self.tasks.revoke_task(task_id)
        self.assertEqual(self.tasks.task(task_id)["state"], "cancelled")
        with self.assertRaises(DistributedError):
            self.run_async(self.runner.execute(task_id))

    def test_route_policy_and_target_changes_invalidate_authorization(self):
        task_id, _ = self.approved()
        self.provider.models["coder-2"] = True
        report = self.run_async(self.make_runner(requested_model="coder-2").execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_route_changed"))

        policy_task, _ = self.approved("create-key-0002")
        self.tasks.policy = AutonomyPolicy(AutonomyPolicyConfig(denied_tools=("fetch_url",)))
        report = self.run_async(self.runner.execute(policy_task))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_policy_changed"))
        self.tasks.policy = AutonomyPolicy()

        target_task, _ = self.approved("create-key-0003")
        self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, "ee" * 32, "python-dev", "small")
        report = self.run_async(self.runner.execute(target_task))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(self.broker.requests, [])

    def test_changed_image_profile_invalidates_plan_approval(self):
        pending_task, pending = self.prepared("pending-profile-key")
        self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
        with self.assertRaises(DistributedError) as changed:
            self.tasks.decide_approval(
                pending_task, pending["approval_id"], principal_token_hash=self.web_principal, approve=True,
                expected_plan_digest=pending["plan_digest"], decision_key="profile-decision-key",
            )
        self.assertEqual(changed.exception.code, "task_target_changed")
        self.tasks.targets[TARGET_ID] = self.target
        task_id, _ = self.approved()
        self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
        with self.assertRaises(DistributedError) as live:
            self.tasks.live_check(task_id)
        self.assertEqual(live.exception.code, "task_target_changed")
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(self.broker.requests, [])

    def test_creation_pins_image_profile_before_planning(self):
        task_id = self.create()
        self.assertEqual(self.tasks.task(task_id)["image_profile_id"], "python-dev")
        self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(self.worker.calls, [])
        self.assertEqual(self.provider.prompts, [])
        self.assertEqual(self.broker.requests, [])

    def test_creation_replay_survives_target_removal(self):
        task_id = self.create()
        del self.tasks.targets[TARGET_ID]
        self.assertEqual(self.create(), task_id)
        with self.assertRaises(DistributedError) as refused:
            self.create("new-target-key-01")
        self.assertEqual(refused.exception.code, "execution_target_unknown")

    def test_profile_drift_during_snapshot_verification_blocks_context_and_planner(self):
        task_id = self.create()
        original = self.worker.run

        def change_profile(*args, **kwargs):
            output = original(*args, **kwargs)
            if output["kind"] == "verify":
                self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            return output

        self.worker.run = change_profile
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(self.worker.calls, ["verify"])
        self.assertEqual(self.provider.prompts, [])
        self.assertEqual(self.broker.requests, [])

    def test_cancellation_during_snapshot_verification_blocks_context_and_planner(self):
        task_id = self.create()
        original = self.worker.run

        def cancel_after_verify(*args, **kwargs):
            output = original(*args, **kwargs)
            if output["kind"] == "verify":
                self.tasks.request_command(task_id, self.web_principal, "cancel", "verify-cancel-key")
            return output

        self.worker.run = cancel_after_verify
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("cancelled", "task_cancelled"))
        self.assertEqual(self.worker.calls, ["verify"])
        self.assertEqual(self.provider.prompts, [])

    def test_cancellation_between_check_and_snapshot_binding_is_cancelled(self):
        task_id = self.create()
        bind_snapshot = self.tasks.bind_snapshot

        def cancel_before_bind(owner, verification):
            self.tasks.request_command(task_id, self.web_principal, "cancel", "bind-cancel-key")
            return bind_snapshot(owner, verification)

        with mock.patch.object(self.tasks, "bind_snapshot", side_effect=cancel_before_bind):
            report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("cancelled", "task_cancelled"))
        self.assertEqual(self.worker.calls, ["verify"])

    def test_cancellation_during_worker_failure_is_recorded_transactionally(self):
        task_id = self.create()

        def cancel_and_fail(*args, **kwargs):
            self.tasks.request_command(task_id, self.web_principal, "cancel", "worker-error-cancel")
            raise WorkerError("query_failed")

        with mock.patch.object(self.worker, "run", side_effect=cancel_and_fail):
            report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("cancelled", "task_cancelled"))

    def test_unresolved_worker_blocks_pre_admission_cancellation_with_live_owner(self):
        task_id = self.create()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        self.tasks.mark_pre_admission_worker_unresolved(owner)
        self.tasks.request_command(task_id, self.web_principal, "cancel", "unresolved-owner-cancel")
        with self.assertRaises(DistributedError) as refused:
            self.tasks.fail_before_admission(owner, "failed", "context_worker_failed", "Worker failed.")
        self.assertEqual(refused.exception.code, "worker_cleanup_unresolved")
        self.assertEqual(self.tasks.task(task_id)["state"], "created")

    def test_profile_drift_during_planning_blocks_validation_and_retry(self):
        task_id = self.create()
        original = self.provider.chat
        planning_calls = 0

        async def change_profile(model, messages, tools):
            nonlocal planning_calls
            if messages[0].content.startswith(PLANNER_PREFIX):
                planning_calls += 1
                self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
                yield ChatEvent(content="invalid plan", done=True)
            else:
                async for event in original(model, messages, tools):
                    yield event

        self.provider.chat = change_profile
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(planning_calls, 1)
        self.assertEqual(self.broker.requests, [])

    def test_profile_drift_fences_each_snapshot_symbol_query(self):
        task_id = self.create()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        repository = WorkerRepository(self.runner, owner, self.tasks.task(task_id), None)
        repository.query("find_symbol", {"name": "add"})
        self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
        with self.assertRaises(DistributedError) as refused:
            repository.query("find_symbol", {"name": "other"})
        self.assertEqual(refused.exception.code, "task_target_changed")
        self.assertEqual(self.worker.calls, ["query"])
        self.tasks.release_owner(owner)

    def test_execution_query_rejects_profile_drift_during_worker_call(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        self.tasks.admit(owner)
        tools = BrokerToolAdapter(self.adapter, owner, {})
        run = self.worker.run

        def drift_after_query(*args, **kwargs):
            result = run(*args, **kwargs)
            self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            return result

        with mock.patch.object(self.worker, "run", side_effect=drift_after_query):
            with self.assertRaises(DistributedError) as refused:
                self.run_async(self.runner._invoke(owner, tools, "find_symbol", {"name": "add"}, "step-1", None))
        self.assertEqual(refused.exception.code, "task_target_changed")
        self.assertEqual(self.worker.calls.count("query"), 1)

    def test_execution_query_rechecks_authority_after_worker_error(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        self.tasks.admit(owner)
        tools = BrokerToolAdapter(self.adapter, owner, {})

        def drift_and_fail(*args, **kwargs):
            self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            raise WorkerError("query_failed")

        with mock.patch.object(self.worker, "run", side_effect=drift_and_fail):
            with self.assertRaises(DistributedError) as refused:
                self.run_async(self.runner._invoke(owner, tools, "find_symbol", {"name": "add"}, "step-1", None))
        self.assertEqual(refused.exception.code, "task_target_changed")

    def test_execution_query_rejects_stale_owner_and_durable_cancellation(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "0b" * 16)
        self.tasks.admit(owner)
        tools = BrokerToolAdapter(self.adapter, owner, {})
        self.tasks.request_command(task_id, self.web_principal, "cancel", "query-cancel-key")
        with self.assertRaises(DistributedError) as cancelled:
            self.run_async(self.runner._invoke(owner, tools, "find_symbol", {"name": "add"}, "step-1", None))
        self.assertEqual(cancelled.exception.code, "task_cancelled")
        self.tasks.release_owner(owner)
        with self.assertRaises(DistributedError) as stale:
            self.run_async(self.runner._invoke(owner, tools, "find_symbol", {"name": "add"}, "step-1", None))
        self.assertEqual(stale.exception.code, "task_owner_stale")
        self.assertNotIn("query", self.worker.calls)

    def test_profile_drift_during_model_call_prevents_tool_dispatch(self):
        task_id, _ = self.approved()
        self.provider.on_step = lambda: self.tasks.targets.update({
            TARGET_ID: ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small"),
        })
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain")
        self.assertFalse(any(request["kind"] == "read_file" for request in self.broker.requests))

    def test_profile_drift_after_broker_start_blocks_admitted_context(self):
        task_id, _ = self.approved()
        context = self.runner._authorized_context
        contexts_before = self.worker.calls.count("context")

        def drift_before_context(owner, task, cancellation, admitted):
            if admitted:
                self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            return context(owner, task, cancellation, admitted)

        with mock.patch.object(self.runner, "_authorized_context", side_effect=drift_before_context):
            report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain")
        self.assertEqual(self.worker.calls.count("context"), contexts_before + 1)
        self.assertFalse(any(prefix.startswith(STEP_PREFIX) for prefix, _ in self.provider.prompts))

    def test_profile_drift_after_review_source_read_prevents_review_model_call(self):
        task_id, _ = self.approved()
        execute = self.adapter.execute

        async def drift_after_read(owner, kind, arguments, **kwargs):
            result = await execute(owner, kind, arguments, **kwargs)
            if kind == "read_file" and kwargs.get("step_id") == "review":
                self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            return result

        with mock.patch.object(self.adapter, "execute", side_effect=drift_after_read):
            report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain")
        self.assertFalse(any(prefix.startswith(REVIEW_PREFIX) for prefix, _ in self.provider.prompts))

    def test_review_retry_is_fenced_after_profile_drift(self):
        task_id, _ = self.approved()
        chat = self.provider.chat
        review_calls = 0

        async def drift_during_review(model, messages, tools):
            nonlocal review_calls
            if messages[0].content.startswith(REVIEW_PREFIX):
                review_calls += 1
                self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
                yield ChatEvent(content="invalid review", done=True)
            else:
                async for event in chat(model, messages, tools):
                    yield event

        self.provider.chat = drift_during_review
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain")
        self.assertEqual(review_calls, 1)

    def test_cancellation_during_review_model_prevents_completion(self):
        task_id, _ = self.approved()
        review_model = ReviewEngine._review_model

        async def cancel_after_review(engine, *args, **kwargs):
            result = await review_model(engine, *args, **kwargs)
            self.tasks.request_command(task_id, self.web_principal, "cancel", "review-cancel-key")
            return result

        with mock.patch.object(ReviewEngine, "_review_model", autospec=True, side_effect=cancel_after_review):
            report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "cancelled")
        self.assertFalse(any(request["kind"] == "complete" for request in self.broker.requests))

    def test_legacy_task_with_unknown_creation_profile_fails_closed(self):
        task_id, _ = self.approved()
        with self.database.connect() as connection:
            connection.execute("ALTER TABLE production_tasks DROP COLUMN image_profile_id")
            connection.execute("PRAGMA user_version = 13")
            connection.commit()
        self.database.initialize()
        self.assertIsNone(self.tasks.task(task_id)["image_profile_id"])
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "task_target_changed"))
        self.assertEqual(self.broker.requests, [])

    def test_admission_uses_approved_image_profile_even_if_target_changes_during_admission(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        live_authority = self.tasks._live_authority

        def change_target(*args, **kwargs):
            approval = live_authority(*args, **kwargs)
            self.tasks.targets[TARGET_ID] = ExecutionTarget(TARGET_ID, IMAGE, "different-profile", "small")
            return approval

        with mock.patch.object(self.tasks, "_live_authority", side_effect=change_target):
            self.tasks.admit(owner)
        self.tasks.targets[TARGET_ID] = self.target
        with self.database.connect() as connection:
            profile = connection.execute(
                "SELECT image_profile_id FROM broker_task_authorizations WHERE task_id = ?", (task_id,),
            ).fetchone()["image_profile_id"]
        self.assertEqual(profile, self.target.image_profile_id)
        self.tasks.live_check(task_id)
        self.sql("UPDATE broker_task_authorizations SET image_profile_id = ? WHERE task_id = ?", ("different-profile", task_id))
        with self.assertRaises(DistributedError) as changed:
            self.tasks.live_check(task_id)
        self.assertEqual(changed.exception.code, "approval_authority_changed")

    def test_older_approval_without_image_profile_fails_closed(self):
        task_id, approval = self.prepared()
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT authority_json FROM production_task_approvals WHERE approval_id = ?", (approval["approval_id"],),
            ).fetchone()
        document = json.loads(row["authority_json"])
        del document["image_profile_id"]
        old_json = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.sql(
            "UPDATE production_task_approvals SET authority_json = ?, authority_digest = ? WHERE approval_id = ?",
            (old_json, hashlib.sha256(old_json.encode()).hexdigest(), approval["approval_id"]),
        )
        with self.assertRaises(DistributedError) as changed:
            self.tasks.decide_approval(
                task_id, approval["approval_id"], principal_token_hash=self.web_principal, approve=True,
                expected_plan_digest=approval["plan_digest"], decision_key="old-approval-key",
            )
        self.assertEqual(changed.exception.code, "approval_authority_changed")

    def test_admitted_task_with_old_or_tampered_authority_cannot_issue_claims(self):
        task_id, approval = self.approved()
        owner = self.tasks.acquire_owner(task_id, "05" * 16)
        self.tasks.admit(owner)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT authority_json FROM production_task_approvals WHERE approval_id = ?", (approval["approval_id"],),
            ).fetchone()
        document = json.loads(row["authority_json"])
        del document["image_profile_id"]
        old_json = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.sql("UPDATE production_task_approvals SET authority_json = ? WHERE approval_id = ?", (old_json, approval["approval_id"]))
        with self.assertRaises(DistributedError) as tampered:
            self.tasks.live_check(task_id)
        self.assertEqual(tampered.exception.code, "approval_authority_changed")
        self.sql(
            "UPDATE production_task_approvals SET authority_digest = ? WHERE approval_id = ?",
            (hashlib.sha256(old_json.encode()).hexdigest(), approval["approval_id"]),
        )
        with self.assertRaises(BrokerRefused) as refused:
            self.run_async(self.adapter.execute(owner, "prepare", {}))
        self.assertEqual(refused.exception.code, "approval_authority_changed")
        self.assertEqual(self.broker.requests, [])
        self.assertEqual(self.slot_holder(), task_id)

    def test_competing_owner_and_stale_owner_are_refused(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "07" * 16)
        with self.assertRaises(DistributedError) as conflict:
            self.tasks.acquire_owner(task_id, "08" * 16)
        self.assertEqual(conflict.exception.code, "task_owner_conflict")
        with self.assertRaises(DistributedError) as busy:
            self.run_async(self.runner.execute(task_id))
        self.assertEqual(busy.exception.code, "task_owner_conflict")
        later = int(time.time()) + self.tasks.owner_ttl_seconds + 1
        successor = self.tasks.acquire_owner(task_id, "08" * 16, now=later)
        self.assertGreater(successor.generation, owner.generation)
        with self.assertRaises(DistributedError) as stale:
            self.tasks.admit(owner, now=later)
        self.assertEqual(stale.exception.code, "task_owner_stale")

    def test_same_owner_identity_cannot_silently_take_over_a_live_lease(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, self.runner.owner_id)
        with self.assertRaises(DistributedError) as conflict:
            self.run_async(self.runner.execute(task_id))
        self.assertEqual(conflict.exception.code, "task_owner_conflict")
        self.tasks.renew_owner(owner)
        self.assertEqual(self.tasks.task(task_id)["owner_generation"], owner.generation)

    def test_execution_authority_is_fixed_at_admission_not_by_approval_expiry(self):
        task_id, approval = self.approved()
        self.tasks.owner_ttl_seconds = 3600
        owner = self.tasks.acquire_owner(task_id, "0c" * 16)
        admitted_at = int(time.time())
        self.tasks.admit(owner, now=admitted_at)
        with self.database.connect() as connection:
            authorization = connection.execute(
                "SELECT expires_at FROM broker_task_authorizations WHERE task_id = ?", (task_id,),
            ).fetchone()
        self.assertEqual(authorization["expires_at"], admitted_at + self.tasks.execution_ttl_seconds)
        # A cleanup operation remains authorized after the approval decision window closed.
        after_approval = approval["expires_at"] + 1
        self.assertLess(after_approval, authorization["expires_at"])
        self.tasks.begin_operation(owner, "a1" * 16, "status", {}, now=after_approval)
        self.tasks.mark_operation(owner, "a1" * 16, "failed", error_code="test", now=after_approval)
        with self.assertRaises(DistributedError) as expired:
            self.tasks.begin_operation(owner, "a2" * 16, "status", {}, now=authorization["expires_at"])
        self.assertEqual(expired.exception.code, "execution_authority_expired")

    def test_runner_budget_must_fit_execution_authority(self):
        with self.assertRaises(ValueError):
            self.make_runner(limits=RunnerLimits(execution_seconds=self.tasks.execution_ttl_seconds))
        # An in-flight operation plus remove must both fit in the cleanup grace after the deadline.
        self.adapter = BrokerExecutionAdapter(
            self.tasks, self.authority, self.broker, operation_timeout=CLEANUP_GRACE_SECONDS / 2 + 1,
        )
        with self.assertRaises(ValueError):
            self.make_runner()

    def test_integration_gate_cannot_authorize_production_tasks(self):
        task_id = self.create()
        token = secrets.token_urlsafe(32)
        gated = CoreBrokerAuthority(
            self.database, self.store, b"\x01" * 32, deployment_id="ef" * 16,
            integration_test_token=token, production_authority=self.tasks,
        )
        with self.assertRaises(DistributedError) as refused:
            gated.authorize_integration_task(
                task_id, target_id=TARGET_ID, plan_id="1" * 32, plan_digest="2" * 64, policy_id="3" * 32,
                policy_version=1, decision_digest="4" * 64, approval_id="5" * 32, approval_digest="6" * 64,
                image_digest=IMAGE, image_profile_id="python-dev", resource_profile_id="small",
                allowed_operations=frozenset({"prepare"}), operator_token=token,
            )
        self.assertEqual(refused.exception.code, "task_not_authorizable")


class ExecutionTests(ProductionTaskHarness):
    def test_full_supervised_lifecycle_produces_provenance_bound_result(self):
        task_id, approval = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "completed", report)
        result = report["result"]
        self.assertFalse(result["client_workspace_modified"])
        self.assertEqual(result["manifest_digest"], self.status["manifest_digest"])
        self.assertEqual(result["plan_digest"], approval["plan_digest"])
        self.assertEqual(result["image_digest"], IMAGE)
        self.assertEqual([item["path"] for item in result["changed_files"]], ["app/calc.py"])
        self.assertIn("-    return a - b\n+    return a + b", result["diff"])
        self.assertEqual(result["verification"]["outcome"], "passed")
        self.assertEqual(result["repair_attempts"], 0)
        self.assertEqual(result["review"]["outcome"], "passed")
        kinds = [kind for _, kind in self.broker.log]
        self.assertEqual(kinds[:2], ["prepare", "start"])
        self.assertEqual(kinds[-3:], ["complete", "collect", "remove"])
        self.assertNotIn("command", kinds)
        self.assertEqual(set(self.claim_states(task_id)), {"completed"})
        self.assertIsNone(self.slot_holder())
        events = self.tasks.events(task_id)
        states = [event["to_state"] for event in events if event["from_state"] != event["to_state"]]
        self.assertEqual(states[-7:], [
            "admitted", "executing", "verifying", "reviewing", "collecting", "cleanup", "completed",
        ])
        self.assertEqual([event["state_version"] for event in events], list(range(1, len(events) + 1)))
        checkpoint = json.loads(self.tasks.task(task_id)["checkpoint_json"])
        self.assertEqual(checkpoint["completed_steps"], ["step-1"])
        self.assertEqual(checkpoint["verification_history"][0]["outcome"], "passed")
        self.assertEqual(checkpoint["review"]["outcome"], "passed")
        # Broker authority is closed after completion; replay of any captured request fails.
        for request in self.broker.requests[:3]:
            self.broker.seen_claims.discard(request["claim"]["claim_id"])
            with self.assertRaises(BrokerTransportRejected):
                self.run_async(self.broker.submit(request))
        # Model tools never include command execution.
        self.assertTrue(all("terminal" not in tools for _, tools in self.provider.prompts))

    def test_cancellation_during_completion_or_collection_never_reports_success(self):
        for index, operation in enumerate(("complete", "collect")):
            with self.subTest(operation=operation):
                self.provider.implementation = [
                    [call("patch_file", path="app/calc.py", old="a - b", new="a + b")],
                ]
                task_id, _ = self.approved(f"cancel-final-{index:04d}")
                cancellation = threading.Event()

                def cancel(kind):
                    if kind == operation:
                        self.tasks.request_command(
                            task_id, self.web_principal, "cancel", f"cancel-command-{index:04d}",
                        )
                        cancellation.set()

                self.broker.hook = cancel
                report = self.run_async(self.runner.execute(task_id, cancellation=cancellation))
                self.assertEqual(report["state"], "cancelled", report)
                self.assertIsNone(report["result"])
                self.assertIsNone(self.slot_holder())
                self.broker.hook = None

    def test_diff_missing_preimage_is_explicitly_incomplete(self):
        self.provider.implementation = [
            [call("write_file", path="app/calc.py", content="def add(a, b):\n    return a + b\n")],
        ]
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "completed", report)
        self.assertTrue(report["result"]["diff_incomplete"])
        self.assertTrue(report["result"]["diff_truncated"])
        self.assertIn("not captured", report["result"]["diff"])
        self.assertIn("return a + b", report["result"]["diff"])

    def test_execution_refuses_context_changed_since_approval(self):
        task_id, _ = self.approved()
        original = self.worker.run

        def altered_context(*args, **kwargs):
            output = original(*args, **kwargs)
            if output["kind"] == "context":
                output["result"]["limitations"].append("Changed context")
            return output

        self.worker.run = altered_context
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "context_changed"))
        self.assertEqual(self.broker.log, [])
        self.assertIsNone(self.slot_holder())

    def test_worker_cancellation_after_admission_cleans_up(self):
        task_id, _ = self.approved()
        original = self.worker.run
        contexts = 0

        def cancel_second_context(*args, **kwargs):
            nonlocal contexts
            if args[3] == "context":
                contexts += 1
                if contexts == 2:
                    raise WorkerError("worker_cancelled")
            return original(*args, **kwargs)

        self.worker.run = cancel_second_context
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "cancelled", report)
        self.assertEqual([kind for _, kind in self.broker.log], ["prepare", "start", "remove"])
        self.assertIsNone(self.slot_holder())

    def test_unresolved_worker_cleanup_cannot_be_settled_by_broker_evidence(self):
        task_id, _ = self.approved()
        original = self.worker.run
        contexts = 0

        def unresolved_second_context(*args, **kwargs):
            nonlocal contexts
            if args[3] == "context":
                contexts += 1
                if contexts == 2:
                    raise WorkerError("worker_cleanup_unresolved")
            return original(*args, **kwargs)

        self.worker.run = unresolved_second_context
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("uncertain", "worker_cleanup_unresolved"))
        with self.assertRaises(DistributedError) as raised:
            self.tasks.reconcile_uncertain(task_id)
        self.assertEqual(raised.exception.code, "worker_cleanup_unresolved")
        self.assertEqual(self.slot_holder(), task_id)

    def test_shutdown_preserves_unresolved_snapshot_worker_classification(self):
        task_id, _ = self.approved()
        original = self.worker.run
        entered = threading.Event()
        contexts = 0

        def unresolved_on_cancel(*args, cancellation=None, **kwargs):
            nonlocal contexts
            if args[3] == "context":
                contexts += 1
                if contexts == 2:
                    entered.set()
                    if cancellation is None or not cancellation.wait(5):
                        raise WorkerError("worker_timeout")
                    raise WorkerError("worker_cleanup_unresolved")
            return original(*args, cancellation=cancellation, **kwargs)

        self.worker.run = unresolved_on_cancel

        async def run():
            cancellation = threading.Event()
            task = asyncio.create_task(self.runner.execute(task_id, cancellation=cancellation))
            for _ in range(500):
                if entered.is_set():
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(entered.is_set())
            task.cancel()
            return await task

        report = self.run_async(run())
        self.assertEqual((report["state"], report["failure_code"]), ("uncertain", "worker_cleanup_unresolved"))
        with self.assertRaises(DistributedError):
            self.tasks.reconcile_uncertain(task_id)
        self.assertEqual(self.slot_holder(), task_id)

    def test_bounded_repair_requires_fresh_verification(self):
        self.provider.implementation = [[call("patch_file", path="app/calc.py", old="a - b", new="a * b")]]
        self.provider.repairs = [[], [call("patch_file", path="app/calc.py", old="a * b", new="a + b")]]
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "completed", report)
        self.assertEqual(report["result"]["repair_attempts"], 2)
        verify_runs = sum(1 for _, kind in self.broker.log if kind == "verify")
        self.assertEqual(verify_runs, 6)

        self.provider.implementation = [[call("patch_file", path="app/calc.py", old="a - b", new="a * b")]]
        self.provider.repairs = [[], [], []]
        task_id, _ = self.approved("create-key-0002")
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "repair_attempts_exhausted"))
        checkpoint = json.loads(self.tasks.task(task_id)["checkpoint_json"])
        self.assertEqual(checkpoint["repairs"], 2)
        self.assertEqual([item["outcome"] for item in checkpoint["verification_history"]],
                         ["code_failure", "code_failure", "code_failure"])
        self.assertIsNone(checkpoint["review"])
        self.assertEqual(len(self.provider.repairs), 1)
        self.assertIsNone(self.slot_holder())

    def test_unsupported_tools_and_out_of_scope_operations_do_not_execute(self):
        self.provider.implementation = [
            [call("terminal", command="rm -rf /", cwd="."), call("fetch_url", url="http://example.com")],
            [call("write_file", path="app/other.py", content="x = 1\n")],
            [call("delete_file", path="tests/test_calc.py")],
            [call("patch_file", path="app/calc.py", old="a - b", new="a + b")],
        ]
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "completed", report)
        kinds = [kind for _, kind in self.broker.log]
        self.assertNotIn("delete_file", kinds)
        self.assertNotIn("write_file", kinds)
        self.assertEqual([item["path"] for item in report["result"]["changed_files"]], ["app/calc.py"])
        with self.assertRaises(UnsupportedOperation):
            self.run_async(self.make_tools(task_id).call("terminal", {"command": "id"}))

    def make_tools(self, task_id):
        from synai.web.broker_adapter import BrokerToolAdapter
        return BrokerToolAdapter(self.adapter, TaskOwner(task_id, "00" * 16, 1), {})

    def test_command_kind_and_journal_bypass_are_refused(self):
        task_id, _ = self.approved()
        owner = self.tasks.acquire_owner(task_id, "09" * 16)
        self.tasks.admit(owner)
        with self.assertRaises(UnsupportedOperation):
            self.run_async(self.adapter.execute(owner, "command", {"argv": ["id"], "cwd": "."}))
        with self.assertRaises(DistributedError) as unjournaled:
            self.authority.issue_claim(task_id, "a" * 32, "prepare", {})
        self.assertEqual(unjournaled.exception.code, "broker_operation_unjournaled")
        # A different task's owner cannot drive this task's operations.
        other_id, _ = self.approved("create-key-0002")
        foreign = TaskOwner(task_id, "09" * 16, owner.generation + 5)
        with self.assertRaises(BrokerRefused):
            self.run_async(self.adapter.execute(foreign, "prepare", {}))
        self.assertEqual(self.tasks.task(other_id)["state"], "approved")
        self.assertEqual(self.broker.requests, [])

    def test_claim_forgery_tamper_and_cross_task_replay_are_rejected(self):
        captured = []
        original = self.broker.submit

        async def capture(request):
            captured.append(json.loads(json.dumps(request)))
            return await original(request)

        self.broker.submit = capture  # type: ignore[method-assign]
        task_id, _ = self.approved()
        self.run_async(self.runner.execute(task_id))
        self.broker.submit = original  # type: ignore[method-assign]
        prepare = captured[0]
        forged = json.loads(json.dumps(prepare))
        forged["claim"]["task_id"] = "f" * 32
        tampered = json.loads(json.dumps(captured[2]))
        tampered["arguments"] = {"path": "tests/test_calc.py"}
        missing = {key: value for key, value in prepare.items() if key != "claim_signature"}
        for request in (forged, tampered, missing):
            with self.assertRaises((BrokerTransportRejected, KeyError)):
                self.run_async(self.broker.submit(request))
        with self.assertRaises(BrokerTransportRejected):
            self.run_async(self.broker.submit(prepare))

    def test_broker_unavailable_and_admission_refusal_release_the_slot(self):
        for index, fault in enumerate(("unavailable", "refuse_admission")):
            self.broker.faults = {"prepare": fault}
            task_id, _ = self.approved(f"fault-key-{index:04d}")
            report = self.run_async(self.runner.execute(task_id))
            self.assertEqual(report["state"], "failed", report)
            self.assertIsNone(self.slot_holder())
            self.assertEqual(self.claim_states(task_id), ["failed"])

    def test_rejection_racing_a_running_mark_is_uncertain_not_refused(self):
        # The Broker replies with an error while Core still shows ``issued``; its delayed
        # running mark commits between the adapter's state read and its fail transition.
        self.broker.faults = {"prepare": "refuse_admission"}
        task_id, _ = self.approved()
        original = self.adapter._claim_state
        raced = []

        def racing_state(issued):
            state = original(issued)
            if state == "issued" and not raced:
                raced.append(True)
                self.authority.mark_operation_running(issued.claim, issued.signature)
            return state

        with mock.patch.object(self.adapter, "_claim_state", side_effect=racing_state):
            report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(raced, [True])
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.slot_holder(), task_id)
        self.assertIn("uncertain", self.claim_states(task_id))
        self.assertNotIn("failed", self.claim_states(task_id)[:1])

    def test_malformed_oversized_mismatched_and_tampered_results_are_uncertain(self):
        for index, fault in enumerate(("malformed", "oversized", "wrong_identity", "tamper_result")):
            self.setUp()
            self.broker.faults = {"start": fault}
            task_id, _ = self.approved(f"result-key-{index:03d}")
            report = self.run_async(self.runner.execute(task_id))
            self.assertEqual(report["state"], "uncertain", (fault, report))
            self.assertEqual(self.slot_holder(), task_id)
            # Uncertain work is never replayed and blocks further admission.
            with self.assertRaises(DistributedError):
                self.run_async(self.runner.execute(task_id))
            other, _ = self.approved(f"result-key-{index:03d}-b")
            report = self.run_async(self.runner.execute(other))
            self.assertEqual(report["failure_code"], "execution_slot_busy")

    def test_timeout_interruption_and_cancellation_are_uncertain(self):
        for index, fault in enumerate(("hang", "crash_after_start", "drop_reply", "error_after_effect")):
            self.setUp()
            self.adapter.operation_timeout = 0.2
            self.broker.faults = {"start": fault}
            task_id, _ = self.approved(f"timeout-key-{index:02d}")
            report = self.run_async(self.runner.execute(task_id))
            self.assertEqual(report["state"], "uncertain", (fault, report))
            self.assertNotIn("issued", self.claim_states(task_id))

        self.setUp()
        self.broker.faults = {"start": "hang"}
        task_id, _ = self.approved("cancel-key-0001")

        async def cancel_in_flight():
            running = asyncio.ensure_future(self.runner.execute(task_id))
            for _ in range(200):
                await asyncio.sleep(0.01)
                if any(kind == "start" for kind in (r["kind"] for r in self.broker.requests)):
                    break
            running.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await running

        self.run_async(cancel_in_flight())
        self.assertEqual(self.tasks.task(task_id)["state"], "uncertain")

    def test_cancellation_between_operations_cleans_up(self):
        cancellation = threading.Event()
        self.provider.on_step = cancellation.set
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id, cancellation=cancellation))
        self.assertEqual((report["state"], report["failure_code"]), ("cancelled", "task_cancelled"))
        self.assertEqual(self.broker.log[-1][1], "remove")
        self.assertIsNone(self.slot_holder())

    def test_revocation_during_execution_never_reports_completion(self):
        task_id, _ = self.approved()
        self.provider.on_step = lambda: self.registry.revoke_device(self.foundation.device_id)
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.slot_holder(), task_id)
        self.assertNotIn("issued", self.claim_states(task_id))

    def test_unrecorded_broker_change_is_a_scope_violation(self):
        def mutate(kind):
            if kind == "complete":
                self.broker.tasks[next(iter(self.broker.tasks))]["files"]["tests/test_calc.py"] = b"pass\n"

        self.broker.hook = mutate
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "change_scope_violation"))
        self.assertIsNone(report["result"])
        self.assertIsNone(self.slot_holder())

    def test_collected_preimage_must_match_the_exact_snapshot(self):
        def mutate(kind):
            if kind == "collect":
                state = self.broker.tasks[next(iter(self.broker.tasks))]
                state["original"]["app/calc.py"] = b"def add(a, b):\n    return 0\n"

        self.broker.hook = mutate
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(
            (report["state"], report["failure_code"]), ("uncertain", "broker_result_preimage_mismatch"),
        )
        self.assertIsNone(report["result"])
        self.assertEqual(self.slot_holder(), task_id)

    def test_missing_verification_is_not_reported_as_success(self):
        status = self.snapshot({"README.md": b"# Notes\n"})
        self.provider.plan = default_plan(paths=("README.md",))
        self.provider.implementation = [[call("patch_file", path="README.md", old="Notes", new="Docs")]]
        task_id, _ = self.approved(snapshot=status)
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual((report["state"], report["failure_code"]), ("failed", "verification_not_passed"))
        self.assertNotIn("verify", [kind for _, kind in self.broker.log])

    def test_disabled_transport_refuses_without_execution(self):
        adapter = BrokerExecutionAdapter(self.tasks, self.authority, DisabledBrokerTransport())
        runner = ProductionTaskRunner(
            self.tasks, adapter, self.worker, self.store, self.provider, requested_model="coder", owner_id="0a" * 16,
        )
        task_id, _ = self.approved()
        report = self.run_async(runner.execute(task_id))
        self.assertEqual(report["state"], "failed")
        self.assertEqual(report["failure_code"], "production_broker_not_qualified")
        self.assertIsNone(self.slot_holder())
        self.assertEqual(self.claim_states(task_id), ["failed"])


class RecoveryTests(ProductionTaskHarness):
    def test_restart_after_claim_issuance_fences_claim_without_replay(self):
        task_id, _ = self.approved()
        original = self.tasks.mark_operation

        def crash(owner, operation_id, state, **kwargs):
            if state == "dispatched":
                raise KeyboardInterrupt("core stopped")
            return original(owner, operation_id, state, **kwargs)

        with mock.patch.object(self.tasks, "mark_operation", side_effect=crash):
            with self.assertRaises(KeyboardInterrupt):
                self.run_async(self.runner.execute(task_id))
        self.assertEqual(self.claim_states(task_id), ["issued"])
        report = self.tasks.recover_after_restart()
        self.assertEqual(report["interrupted"], [task_id])
        self.assertEqual(self.claim_states(task_id), ["failed"])
        self.assertEqual(self.broker.requests, [])
        self.assertIsNone(self.slot_holder())

    def test_restart_after_dispatch_is_uncertain_and_holds_the_slot(self):
        task_id, _ = self.approved()

        def crash(kind):
            if kind == "start":
                raise KeyboardInterrupt("core stopped mid-dispatch")

        self.broker.hook = crash
        with self.assertRaises(KeyboardInterrupt):
            self.run_async(self.runner.execute(task_id))
        report = self.tasks.recover_after_restart()
        self.assertEqual(report["uncertain"], [task_id])
        task = self.tasks.task(task_id)
        self.assertEqual((task["state"], task["failure_code"]), ("uncertain", "restart_execution_unresolved"))
        self.assertEqual(self.slot_holder(), task_id)
        with self.assertRaises(DistributedError) as refusal:
            self.tasks.reconcile_uncertain(task_id)
        self.assertEqual(refusal.exception.code, "worker_cleanup_unresolved")
        self.assertNotIn("issued", self.claim_states(task_id))
        self.assertNotIn("running", self.claim_states(task_id))
        with self.assertRaises(DistributedError):
            self.run_async(self.runner.execute(task_id))

    def test_recovery_skips_tasks_with_a_live_owner(self):
        task_id = self.create()
        owner = self.tasks.acquire_owner(task_id, "0d" * 16)
        report = self.tasks.recover_after_restart()
        self.assertEqual((report["owned"], report["resumable"]), ([task_id], []))
        self.assertEqual(self.tasks.task(task_id)["owner_generation"], owner.generation)
        later = int(time.time()) + self.tasks.owner_ttl_seconds + 1
        self.assertEqual(self.tasks.recover_after_restart(now=later)["resumable"], [task_id])

    def test_heartbeat_keeps_the_lease_live_across_long_model_calls(self):
        self.tasks.owner_ttl_seconds = 3
        self.provider.step_delay = 4.0
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "completed", report)

    def test_reconciliation_uses_only_durable_broker_records(self):
        self.broker.faults = {"remove": "drop_reply"}
        task_id, _ = self.approved()
        report = self.run_async(self.runner.execute(task_id))
        self.assertEqual(report["state"], "uncertain", report)
        self.assertEqual(self.slot_holder(), task_id)
        requests = len(self.broker.requests)
        outcome = self.tasks.reconcile_uncertain(task_id)
        self.assertEqual(outcome["state"], "failed")
        self.assertIsNone(self.slot_holder())
        self.assertEqual(len(self.broker.requests), requests)
        self.assertEqual(self.tasks.task(task_id)["failure_code"], "cleanup_unresolved")

    def test_reconciliation_revalidates_durable_results_and_refuses_rejected_ones(self):
        # Core durably recorded an evidence-free removal, then the reply was lost.
        self.broker.faults = {"remove": "drop_reply"}
        self.broker.result_override = {"remove": {"state": "removed"}}
        task_id, _ = self.approved()
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "uncertain")
        outcome = self.tasks.reconcile_uncertain(task_id)
        self.assertEqual((outcome["state"], outcome["reconciled"]), ("uncertain", False))
        self.assertEqual(self.slot_holder(), task_id)

        # The adapter already rejected this delivered result; reconciliation must not accept it.
        self.setUp()
        self.broker.result_override = {"remove": {"state": "removed"}}
        task_id, _ = self.approved()
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "uncertain")
        self.assertEqual(self.tasks.reconcile_uncertain(task_id)["reconciled"], False)
        self.assertEqual(self.slot_holder(), task_id)

    def test_model_call_cannot_outlive_the_execution_deadline(self):
        self.provider.step_delay = 30.0
        runner = self.make_runner(owner_id="0e" * 16, limits=RunnerLimits(execution_seconds=1.0))
        task_id, _ = self.approved()
        started = time.monotonic()
        report = self.run_async(runner.execute(task_id))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual((report["state"], report["failure_code"]), ("timed_out", "task_deadline"))
        self.assertEqual(self.broker.log[-1][1], "remove")
        self.assertIsNone(self.slot_holder())

    def test_reconciliation_refuses_without_removal_evidence(self):
        pending = self.create("create-key-0002")
        task_id, _ = self.approved()
        self.provider.on_step = lambda: self.registry.revoke_device(self.foundation.device_id)
        self.assertEqual(self.run_async(self.runner.execute(task_id))["state"], "uncertain")
        outcome = self.tasks.reconcile_uncertain(task_id)
        self.assertEqual((outcome["state"], outcome["reconciled"], outcome["removal_proven"]), ("uncertain", False, False))
        self.assertEqual(self.slot_holder(), task_id)
        with self.assertRaises(DistributedError) as refused:
            self.tasks.reconcile_uncertain(pending)
        self.assertEqual(refused.exception.code, "task_not_uncertain")

    def test_restart_before_approval_is_resumable(self):
        task_id = self.create()
        self.assertEqual(self.tasks.recover_after_restart()["resumable"], [task_id])
        report = self.run_async(self.runner.prepare(task_id))
        self.assertEqual(report["state"], "awaiting_approval")


class BoundaryTests(unittest.TestCase):
    def test_chat_and_web_routes_do_not_reach_production_execution(self):
        root = Path(__file__).resolve().parents[1] / "synai" / "web"
        for name in ("chat.py", "app.py", "schemas.py", "projects.py"):
            source = (root / name).read_text(encoding="utf-8")
            for forbidden in ("task_lifecycle", "broker_adapter", "ProductionTaskRunner", "BrokerExecutionAdapter"):
                self.assertNotIn(forbidden, source, f"{name} must not reference {forbidden}")

    def test_disabled_transport_is_the_only_production_transport(self):
        async def submit():
            await DisabledBrokerTransport().submit({})

        from synai.web.broker_adapter import BrokerTransportUnavailable
        with self.assertRaises(BrokerTransportUnavailable):
            asyncio.run(submit())


class RealWorkerTests(ProductionTaskHarness):
    def test_prepare_uses_supervised_snapshot_worker_without_core_source_reads(self):
        from synai.intelligence.worker import SnapshotWorker

        try:
            worker = SnapshotWorker(self.store)
        except (OSError, RuntimeError, WorkerError) as exc:  # pragma: no cover - environment dependent
            self.skipTest(f"Supervised snapshot worker unavailable: {exc}")
        with worker, mock.patch(
            "synai.web.snapshots.SnapshotStore.open_source", side_effect=AssertionError("Core must not open source"),
        ), mock.patch(
            "synai.web.snapshots.SnapshotStore._read_private_file", side_effect=AssertionError("Core must not read source"),
        ):
            runner = ProductionTaskRunner(
                self.tasks, self.adapter, worker, self.store, self.provider, requested_model="coder", owner_id="0b" * 16,
            )
            task_id = self.create()
            try:
                report = asyncio.run(runner.prepare(task_id))
            except WorkerError as exc:  # pragma: no cover - environment dependent
                self.skipTest(f"Supervised snapshot worker unavailable: {exc.code}")
        if report["state"] == "failed" and report["failure_code"] == "context_worker_failed":
            self.skipTest("Supervised snapshot worker cannot start in this environment")
        self.assertEqual(report["state"], "awaiting_approval", report)


if __name__ == "__main__":
    unittest.main()

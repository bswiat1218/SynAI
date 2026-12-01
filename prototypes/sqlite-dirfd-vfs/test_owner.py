"""Owner feasibility evidence only: no owner, listener, production DB or authority.

In-memory fixtures exercise the *existing* Registry domain methods, not its
storage/durability boundary. The native loading probe runs in a disposable
child because the prototype VFS pins its root until process exit.
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
from dataclasses import replace
import inspect
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from synai.broker.config import BrokerConfig, QuotaSlot
from synai.broker.protocol import (
    BrokerError, MAX_REQUEST_BYTES, TaskClaim, canonical_json, sign_claim,
)
from synai.broker.registry import BrokerRegistry, RegistryTrust


HERE = Path(__file__).resolve().parent
CLAIM_TIME = 1_800_000_000
PRIVATE_KEY = bytes(range(32))
PUBLIC_KEY = Ed25519PrivateKey.from_private_bytes(PRIVATE_KEY).public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw,
)


def policy() -> BrokerConfig:
    # Construction does not validate/provision a deployment or touch these paths.
    return BrokerConfig(
        state_dir=HERE / "unused-feasibility-state",
        podman="not-invoked",
        image="registry.invalid/test@sha256:" + "a" * 64,
        image_digest="sha256:" + "a" * 64,
        core_uid=os.geteuid() + 1,
        service_uid=os.geteuid(),
        service_gid=os.getegid(),
        claim_key=PUBLIC_KEY,
        core_ca_file=HERE / "unused-ca",
        broker_cert_file=HERE / "unused-cert",
        broker_key_file=HERE / "unused-key",
        quota_slots=(QuotaSlot(
            slot_id="slot-00",
            path=HERE / "unused-mount" / "tasks" / "slot-00",
            mount_path=HERE / "unused-mount",
            filesystem_uuid="11111111-1111-4111-8111-111111111111",
            project_id=29001,
        ),),
    )


class MemorySemantics(BrokerRegistry):
    """Test seam, deliberately NOT a registry owner or VFS adapter."""

    def __init__(self) -> None:
        super().__init__(policy())
        self.memory = sqlite3.connect(":memory:", isolation_level=None)
        self.memory.row_factory = sqlite3.Row
        self.memory.execute("PRAGMA foreign_keys=ON")
        # Use the exact current production DDL, including all six tables,
        # NOT NULL/UNIQUE/FK/CHECK constraints and indexes. Do not execute the
        # filesystem provisioning, migrations, recovery or fchmod code.
        source = ast.parse(textwrap.dedent(inspect.getsource(
            BrokerRegistry._initialize_schema,
        )))
        scripts = [
            node.args[0].value
            for node in ast.walk(source)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "executescript"
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ]
        if len(scripts) != 2:
            raise AssertionError("Reassess fixture against changed production DDL")
        for script in scripts:
            self.memory.executescript(script)
        for slot in self.config.quota_slots:
            slot.validate()  # Metadata only; no provisioning or quota query.
            self.memory.execute(
                "INSERT INTO broker_slots "
                "(slot_id, path, filesystem_uuid, project_id, byte_limit, inode_limit, "
                "state, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'free', 1)",
                (slot.slot_id, str(slot.path), slot.filesystem_uuid, slot.project_id,
                 slot.byte_limit, slot.inode_limit),
            )
        self.trust = RegistryTrust.RECOVERABLE  # In-memory semantic model only.
        self.sequence = 0
        self.ready_task: TaskClaim | None = None

    @contextmanager
    def connect(self):
        yield self.memory

    def close(self) -> None:
        self.memory.close()
        super().close()

    def request(self, kind: str, task_number: int) -> TaskClaim:
        self.sequence += 1
        identity = f"{self.sequence:032x}"
        allocation = f"{100_000 + task_number:032x}"
        return TaskClaim(
            schema_version=1, task_id=f"{task_number:032x}",
            project_id="2" * 32, snapshot_id="3" * 32,
            snapshot_digest="b" * 64, operation_id=identity,
            arguments_digest="b" * 64, deadline=CLAIM_TIME + 120, target_id="4" * 32,
            profile=self.config.profile.name, tool_kind=kind, plan_digest="5" * 64,
            policy_decision_id="6" * 32, policy_version=1, approval_id="7" * 32,
            lease_generation=1, fencing_token="f" * 48,
            image_digest=self.config.image_digest.removeprefix("sha256:"),
            resource_profile=self.config.profile.name, issued_at=CLAIM_TIME,
            claim_id=identity, issuer="synai-core:" + "9" * 32,
            audience="synai-broker:" + allocation, allocation_id=allocation,
            plan_id="b" * 32, policy_id="c" * 32, decision_digest="d" * 64,
            approval_digest="e" * 64, replay_nonce=identity, request_id=identity,
        )

    def prepare_task(self, number: int = 1) -> TaskClaim:
        claim = self.request("prepare", number)
        self.authorize(claim, sign_claim(claim, PRIVATE_KEY))
        self.complete_operation(claim.operation_id, "completed")
        self.transition(claim.task_id, "ready")
        self.ready_task = claim
        return claim

    def operation(self, state: str = "running") -> str:
        task = self.ready_task or self.prepare_task()
        claim = self.request("status", int(task.task_id, 16))
        self.authorize(claim, sign_claim(claim, PRIVATE_KEY))
        self.begin_operation(claim.operation_id)
        if state == "uncertain":
            self.complete_operation(claim.operation_id, state)
        return claim.operation_id

    def container(self) -> str:
        task = self.ready_task or self.prepare_task()
        self.reserve_container(task.task_id, task.allocation_id)
        self.bind_container(task.task_id, task.allocation_id, f"{int(task.task_id, 16):064x}")
        return task.task_id

    def retire_task(self, task: TaskClaim) -> None:
        # Registry-level lifecycle model, not runtime termination evidence.
        removal = self.request("remove", int(task.task_id, 16))
        self.authorize(removal, sign_claim(removal, PRIVATE_KEY))
        self.begin_operation(removal.operation_id)
        self.transition(task.task_id, "cleaning_up")
        self.mark_container(task.task_id, "removed", cleanup="offline-model-only")
        self.transition(task.task_id, "removed")
        self.mark_slot_release_pending(
            task.task_id, removal.operation_id, "offline-model-only",
        )
        self.release_slot(
            task.task_id, "offline-model-only", operation_id=removal.operation_id,
            result_json='{"state":"removed"}', deadline=removal.deadline,
        )
        self.ready_task = None
        self._verify_ownership(self.memory)
        if self.memory.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise AssertionError("Fixture violated production foreign keys")


class OwnerContractFeasibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = self.enterContext(patch("synai.broker.registry.time.time", return_value=CLAIM_TIME))
        self.registry = MemorySemantics()
        self.addCleanup(self.registry.close)

    def tearDown(self) -> None:
        self.registry._verify_ownership(self.registry.memory)
        self.assertIsNone(
            self.registry.memory.execute("PRAGMA foreign_key_check").fetchone(),
        )

    def test_stale_caller_time_cannot_authorize_an_expired_claim(self):
        claim = self.registry.request("prepare", 1)
        self.clock.return_value = claim.deadline
        with self.assertRaises(BrokerError) as refused:
            self.registry.authorize(claim, sign_claim(claim, PRIVATE_KEY), now=claim.issued_at)
        self.assertEqual(refused.exception.code, "claim_invalid")
        self.assertEqual(self.registry.slot_configurations()[0]["state"], "free")
        self.assertEqual(self.registry.memory.execute("SELECT COUNT(*) FROM broker_operations").fetchone()[0], 0)

    def test_existing_completion_accepts_result_larger_than_broker_request_ceiling(self):
        operation_id = self.registry.operation()
        result = "x" * (MAX_REQUEST_BYTES + 1)
        self.registry.complete_operation(operation_id, "uncertain", result)
        records = self.registry.uncertain_operations()
        self.assertEqual(records[0]["result_json"], result)
        wire = canonical_json([dict(row) for row in records])
        self.assertGreater(len(wire), MAX_REQUEST_BYTES)
        # Completion itself returns None; a later history query returns the
        # stored value intact. This is not an oversized mutation-reply proof.
        self.assertEqual(records[0]["state"], "uncertain")

    def test_result_json_is_an_opaque_string_not_a_strict_json_object(self):
        operation_id = self.registry.operation()
        self.registry.complete_operation(operation_id, "uncertain", "not JSON")
        self.assertEqual(
            self.registry.uncertain_operations()[0]["result_json"], "not JSON",
        )

    def test_container_evidence_accepts_values_larger_than_broker_request_ceiling(self):
        task_id = self.registry.container()
        evidence = "e" * (MAX_REQUEST_BYTES + 1)
        self.registry.record_reconciliation(task_id, "quarantined", evidence)
        self.registry.mark_container(
            task_id, "terminated", termination=evidence, cleanup=evidence,
        )
        row = self.registry.memory.execute(
            "SELECT * FROM broker_containers WHERE task_id = ?", (task_id,),
        ).fetchone()
        for name in (
            "reconciliation_evidence", "termination_evidence", "cleanup_evidence",
        ):
            self.assertEqual(row[name], evidence)
        self.assertGreater(len(canonical_json(dict(row))), MAX_REQUEST_BYTES)

    def test_historical_containers_grow_through_sequential_reuse_of_one_slot(self):
        # Preserve the reachable inventory bound (one slot, max_active_tasks=1).
        # Retired container/task history is not the concurrently assigned set.
        for number in range(1, 514):
            task = self.registry.prepare_task(number)
            self.registry.container()
            self.registry.retire_task(task)
        trace = []
        self.registry.memory.set_trace_callback(trace.append)
        rows = self.registry.container_records()
        self.assertIsInstance(rows, tuple)
        self.assertEqual(len(rows), 513)
        self.assertTrue(all(row["lifecycle_state"] == "removed" for row in rows))
        self.assertTrue(all(row["task_state"] == "removed" for row in rows))
        self.assertEqual(rows[0]["task_id"], f"{1:032x}")
        self.assertEqual(rows[-1]["task_id"], f"{513:032x}")
        self.assertNotIn("LIMIT", trace[-1].upper())
        self.assertEqual(
            tuple(inspect.signature(BrokerRegistry.container_records).parameters),
            ("self",),
        )
        # Fixed inventory responses remain fixed, not historical/unbounded.
        slots = self.registry.slot_configurations()
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0]["state"], "free")
        self.assertEqual(self.registry.pending_slot_releases(), ())
        self.assertEqual(self.registry.storage_role_configurations(), ())
        self.assertLess(
            self.registry.memory.execute("PRAGMA page_count").fetchone()[0]
            * self.registry.memory.execute("PRAGMA page_size").fetchone()[0],
            512 * 1024 * 1024,
        )

    def test_separate_owner_sidecar_is_rejected_by_existing_broker_uid_check(self):
        # Hypothetical identity model only. No identity or file mode is changed.
        info = SimpleNamespace(
            st_mode=stat.S_IFREG | 0o600,
            st_uid=self.registry.config.service_uid + 1,
            st_gid=self.registry.config.service_gid,
        )
        directory = SimpleNamespace(fd=123, open=Mock(return_value=124))
        with (
            patch.object(self.registry, "_state_directory", return_value=directory),
            patch("synai.broker.registry.os.fstat", return_value=info),
            patch("synai.broker.registry.os.close") as close,
        ):
            with self.assertRaises(BrokerError) as error:
                self.registry._verify_sidecar("-wal")
        self.assertEqual(error.exception.code, "registry_identity_mismatch")
        self.assertEqual(error.exception.status_code, 503)
        close.assert_called_once_with(124)

    def test_changing_service_uid_to_owner_also_changes_existing_seal_policy(self):
        before = self.registry._policy_digest()
        changed = BrokerRegistry(replace(
            self.registry.config,
            service_uid=self.registry.config.service_uid + 1,
        ))
        self.addCleanup(changed.close)
        self.assertNotEqual(before, changed._policy_digest())

    def test_required_interpreter_can_pin_native_vfs_in_disposable_child(self):
        self.assertTrue(hasattr(sqlite3.Connection, "load_extension"))
        self.assertTrue(hasattr(sqlite3.Connection, "enable_load_extension"))
        self.assertTrue((HERE / "dirfd_vfs.so").is_file(), "parent-built VFS is required")
        script = """
import os, sqlite3, sys
root, extension = sys.argv[1:]
fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
loader = sqlite3.connect(":memory:")
try:
    loader.enable_load_extension(True)
    try:
        loader.load_extension(extension)
    finally:
        loader.enable_load_extension(False)
    loader.execute("select dirfd_vfs_root(?)", (fd,)).fetchone()
finally:
    os.close(fd)
    loader.close()
db = sqlite3.connect("file:owner-feasibility.db?vfs=dirfd_prototype", uri=True)
try:
    assert db.execute("pragma journal_mode=wal").fetchone() == ("wal",)
    db.execute("create table probe(value)")
    db.execute("insert into probe values(42)")
    db.commit()
    assert db.execute("select value from probe").fetchone() == (42,)
    assert db.execute("pragma integrity_check").fetchone() == ("ok",)
finally:
    db.close()
"""
        with tempfile.TemporaryDirectory(prefix="owner-feasibility-", dir=HERE) as root:
            completed = subprocess.run(
                [sys.executable, "-B", "-c", script, root, str(HERE / "dirfd_vfs.so")],
                check=True, capture_output=True, text=True, timeout=20,
                env={**os.environ, "TMPDIR": str(HERE.parent.parent),
                     "PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(completed.returncode, 0)
            self.assertTrue((Path(root) / "owner-feasibility.db").is_file())
            for suffix in ("-wal", "-shm", "-journal"):
                self.assertFalse((Path(root) / ("owner-feasibility.db" + suffix)).exists())


if __name__ == "__main__":
    unittest.main()

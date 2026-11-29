from __future__ import annotations

import asyncio
import base64
import contextlib
import errno
import hashlib
import json
import multiprocessing
import os
import secrets
import sqlite3
import stat
import tempfile
import threading
import time
import tokenize
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from synai.coding_agent import PlanOperation, Planner, PlanningRequest, PlanningWorkspace
from synai.intelligence import IndexLimits, RepositoryIndex
from synai.web.app import create_app
from synai.web.config import WebConfig
from synai.web.database import MetadataDatabase
from synai.web.distributed import (
    DEVICE_CREDENTIAL_LIFETIME_SECONDS,
    DevicePrincipal,
    DistributedError,
    DistributedRegistry,
    Enrollment,
    SUPPORTED_PROTOCOL_VERSIONS,
    canonical_json,
    device_request_message,
    enrollment_message,
)
from synai.web.snapshots import SnapshotLimits, SnapshotStore, _SnapshotRepositoryIndex
from tests.test_planner import FakeProvider, make_plan


PASSWORD = "correct horse battery staple"
ORIGIN = "http://127.0.0.1:8765"
CAPABILITIES = {
    "agent_version": "test-client/1",
    "platform": "linux",
    "architecture": "x86_64",
    "features": ["snapshot-v1"],
}


def _expire_in_process(data_root, now, started, finished, result) -> None:
    database = MetadataDatabase(Path(data_root))
    store = SnapshotStore(database, DistributedRegistry(database))
    try:
        started.set()
        result.send(("ok", store.expire(now)))
    except Exception as exc:
        result.send(("error", type(exc).__name__, str(exc)))
    finally:
        finished.set()
        result.close()


def _begin_upload_in_process(
    data_root, principal, project_id, binding_id, manifest, now, started, finished, result,
) -> None:
    database = MetadataDatabase(Path(data_root))
    store = SnapshotStore(database, DistributedRegistry(database))
    try:
        started.set()
        upload = store.begin(
            principal, project_id, binding_id, manifest,
            idempotency_key="concurrent-upload-key-02", now=now,
        )
        result.send(("ok", upload["upload_id"]))
    except Exception as exc:
        result.send(("error", type(exc).__name__, str(exc)))
    finally:
        finished.set()
        result.close()


def _crash_view_in_process(data_root, project_id, snapshot_id, boundary) -> None:
    database = MetadataDatabase(Path(data_root))
    store = SnapshotStore(database, DistributedRegistry(database))
    if boundary == "writing":
        def crash_write(descriptor, data):
            os.write(descriptor, data[:1])
            os.fsync(descriptor)
            os._exit(71)

        store._write_all = crash_write
    elif boundary == "renamed":
        def crash_after_rename(path):
            if path == store.views:
                os._exit(72)

        store._fsync_directory = crash_after_rename
    store.open_source(project_id, snapshot_id)
    os._exit(70)


def _crash_commit_in_process(data_root, principal, upload_id) -> None:
    database = MetadataDatabase(Path(data_root))
    store = SnapshotStore(database, DistributedRegistry(database))
    fsync_directory = store._fsync_directory

    def crash_after_rename(path):
        if path == store.snapshots:
            os._exit(73)
        fsync_directory(path)

    store._fsync_directory = crash_after_rename
    store.commit(principal, upload_id)
    os._exit(70)


def _crash_expiry_in_process(data_root, target_name) -> None:
    database = MetadataDatabase(Path(data_root))
    store = SnapshotStore(database, DistributedRegistry(database))
    unlink = os.unlink

    def crash_after_unlink(path, *args, **kwargs):
        unlink(path, *args, **kwargs)
        if path == target_name:
            os._exit(74)

    os.unlink = crash_after_unlink
    store.expire()
    os._exit(70)


def _drop_v12_schema(connection) -> None:
    """Remove schema-v12 production-task and v13 reconciliation tables to simulate an older database."""
    for table in (
        "broker_claim_acknowledgements", "production_reconciliation_audit", "production_reconciliation_decisions",
        "production_reconciliation_evidence", "production_reconciliation_requests",
        "production_execution_slot", "production_task_operations", "production_task_events",
        "production_task_approvals", "production_tasks",
    ):
        connection.execute(f"DROP TABLE IF EXISTS {table}")


def _drop_v10_schema(connection) -> None:
    """Remove schema-v10 and later additions so a test can simulate an older database."""
    _drop_v12_schema(connection)
    connection.execute("DROP TABLE IF EXISTS snapshot_commit_journal")
    for table in ("snapshot_uploads", "immutable_snapshots", "snapshot_view_staging", "snapshot_views"):
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,),
        ).fetchone() is not None:
            for column in ("charged_bytes", "charged_inodes"):
                connection.execute(f"ALTER TABLE {table} DROP COLUMN {column}")


class _Provider:
    async def list_models(self):
        return []

    async def capabilities(self, name: str):
        raise NotImplementedError

    async def chat(self, model: str, messages: list, tools: list):
        raise AssertionError("Distributed Phase 13C must not execute AI tasks")
        yield


class DistributedFoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = MetadataDatabase(self.root / "data")
        self.database.initialize()
        self.registry = DistributedRegistry(self.database)
        self.snapshots = SnapshotStore(self.database, self.registry)
        self.snapshots.initialize()
        self.key = Ed25519PrivateKey.generate()
        self.challenge = self.registry.create_pairing_challenge(now=1000)
        public_key = self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        self.public_key = public_key
        signed = enrollment_message(
            self.challenge.challenge_id, self.challenge.secret,
            public_key, 1, CAPABILITIES,
        )
        self.enrollment = Enrollment(
            self.challenge.challenge_id,
            self.challenge.secret,
            base64.b64encode(public_key).decode("ascii"),
            1,
            CAPABILITIES,
            base64.b64encode(self.key.sign(signed)).decode("ascii"),
        )
        self.pending_credential = self.registry.enroll(self.enrollment, now=1001)
        self.device_id = self.pending_credential.device_id
        self.project = self.registry.create_project("A logical project", "project-key-000001", now=1002)
        self.registry.authorize_device(self.device_id, now=1003)
        self.credential = self.pending_credential.credential
        self.binding = self.registry.create_binding(
            str(self.project.project_id), self.device_id, "My laptop", now=1004,
        )
        self.principal = self.authenticate(now=1005)

    def authenticate(self, now: int = 1005, nonce: str | None = None) -> DevicePrincipal:
        raw_nonce = nonce or secrets.token_urlsafe(18)
        timestamp = str(now)
        body = b""
        signed = device_request_message("GET", "/device/test", now, raw_nonce, body)
        return self.registry.authenticate_device(
            self.credential, self.device_id, timestamp, raw_nonce,
            base64.b64encode(self.key.sign(signed)).decode("ascii"),
            "GET", "/device/test", body, now=now,
        )

    def open_test_snapshot(self, data: bytes, path: str = "src/safe.py"):
        now = int(time.time())
        manifest = [{
            "path": path, "file_type": "regular", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        self.snapshots.accept_chunk(self.principal, upload["upload_id"], 0, 0, data, now=now + 1)
        snapshot = self.snapshots.commit(self.principal, upload["upload_id"], now=now + 2)
        return self.snapshots.open_source(
            str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 3,
        )

    def replace_test_source_view(self, adapter, data: bytes) -> None:
        adapter.root.rename(adapter.root.with_name(adapter.root.name + "-original"))
        adapter.root.mkdir(mode=0o700)
        (adapter.root / "src").mkdir(mode=0o700)
        (adapter.root / "src" / "safe.py").write_bytes(data)

    def test_pairing_requires_proof_operator_authorization_and_single_use(self) -> None:
        self.assertEqual(self.pending_credential.state, "pending")
        self.assertEqual(self.registry.device_metadata(self.device_id, now=1002)["state"], "authorized")
        challenge = self.registry.create_pairing_challenge(now=2000)
        key = Ed25519PrivateKey.generate()
        public_key = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        proof = key.sign(enrollment_message(
            challenge.challenge_id, challenge.secret, public_key, 1, CAPABILITIES,
        ))
        pending = self.registry.enroll(Enrollment(
            challenge.challenge_id, challenge.secret,
            base64.b64encode(public_key).decode("ascii"), 1, CAPABILITIES,
            base64.b64encode(proof).decode("ascii"),
        ), now=2001)
        self.assertEqual(pending.state, "pending")
        with self.assertRaises(DistributedError) as unauthorized:
            self.registry.create_binding(str(self.project.project_id), pending.device_id, "nope", now=2002)
        self.assertEqual(unauthorized.exception.code, "device_not_authorized")
        with self.assertRaises(DistributedError) as replay:
            self.registry.enroll(self.enrollment, now=1002)
        self.assertEqual(replay.exception.code, "pairing_replayed_or_expired")

    def test_forged_proof_expired_pairing_and_protocol_rejected(self) -> None:
        challenge = self.registry.create_pairing_challenge(now=10)
        forged = Enrollment(
            challenge.challenge_id,
            challenge.secret,
            self.enrollment.public_key,
            1,
            CAPABILITIES,
            self.enrollment.signature,
        )
        with self.assertRaises(DistributedError) as bad_proof:
            self.registry.enroll(forged, now=11)
        self.assertEqual(bad_proof.exception.code, "device_proof_invalid")
        with self.assertRaises(DistributedError) as expired:
            self.registry.enroll(self.enrollment, now=1301)
        self.assertEqual(expired.exception.code, "pairing_replayed_or_expired")

        unsupported = Enrollment(
            challenge.challenge_id, challenge.secret, self.enrollment.public_key,
            99, CAPABILITIES, self.enrollment.signature,
        )
        with self.assertRaises(DistributedError) as version:
            self.registry.enroll(unsupported, now=11)
        self.assertEqual(version.exception.code, "protocol_unsupported")
        self.assertEqual(SUPPORTED_PROTOCOL_VERSIONS, frozenset({1}))

    def test_concurrent_enrollment_consumes_challenge_once(self) -> None:
        challenge = self.registry.create_pairing_challenge()
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        signature = key.sign(enrollment_message(
            challenge.challenge_id, challenge.secret, public, 1, CAPABILITIES,
        ))
        request = Enrollment(
            challenge.challenge_id, challenge.secret,
            base64.b64encode(public).decode("ascii"), 1, CAPABILITIES,
            base64.b64encode(signature).decode("ascii"),
        )

        def enroll():
            try:
                return self.registry.enroll(request)
            except DistributedError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: enroll(), range(2)))
        self.assertEqual(sum(not isinstance(value, DistributedError) for value in outcomes), 1)
        self.assertEqual(sum(isinstance(value, DistributedError) for value in outcomes), 1)

    def test_device_auth_replay_expiration_revocation_and_credential_rotation(self) -> None:
        metadata = self.registry.device_metadata(self.device_id, now=1006)
        self.assertEqual(metadata["state"], "authorized")
        self.assertEqual(metadata["last_authenticated_activity_at"], 1005)
        self.assertTrue(metadata["recently_active"])
        self.assertEqual(metadata["connection_state"], "not_supported")
        self.assertFalse(metadata["connected"])

        with self.assertRaises(DistributedError) as replay:
            timestamp, nonce = 1005, "replay-nonce-abcdefghijkl"
            signature = base64.b64encode(self.key.sign(device_request_message(
                "GET", "/device/test", timestamp, nonce, b"",
            ))).decode("ascii")
            headers = (
                self.credential, self.device_id, str(timestamp), nonce, signature,
                "GET", "/device/test", b"",
            )
            self.registry.authenticate_device(*headers, now=timestamp)
            self.registry.authenticate_device(*headers, now=timestamp)
        self.assertEqual(replay.exception.code, "device_request_replayed")
        with self.assertRaises(DistributedError) as stale:
            timestamp, nonce = 1005, secrets.token_urlsafe(18)
            proof = base64.b64encode(self.key.sign(device_request_message(
                "GET", "/device/test", timestamp, nonce, b"",
            ))).decode("ascii")
            self.registry.authenticate_device(
                self.credential, self.device_id, str(timestamp), nonce, proof,
                "GET", "/device/test", b"", now=1100,
            )
        self.assertEqual(stale.exception.code, "device_request_expired")
        old_principal = self.principal
        rotated = self.registry.rotate_device_credential(old_principal, now=1006)
        self.assertEqual(rotated.credential_expires_at, 1006 + DEVICE_CREDENTIAL_LIFETIME_SECONDS)
        with self.assertRaises(DistributedError):
            self.registry.authenticate_device(
                self.credential, self.device_id, "1007", secrets.token_urlsafe(18),
                "", "GET", "/device/test", b"", now=1007,
            )
        self.registry.revoke_device(self.device_id, now=1008)
        with self.assertRaises(DistributedError) as revoked:
            self.registry.authenticate_device(
                rotated.credential, self.device_id, "1009", secrets.token_urlsafe(18),
                "", "GET", "/device/test", b"", now=1009,
            )
        self.assertEqual(revoked.exception.code, "device_credential_invalid")

    def test_logical_identity_dedup_binding_ownership_and_staleness(self) -> None:
        duplicate = self.registry.create_project("A logical project", "project-key-000001", now=2000)
        self.assertEqual(duplicate.project_id, self.project.project_id)
        with self.assertRaises(DistributedError) as conflict:
            self.registry.create_project("Different name", "project-key-000001", now=2000)
        self.assertEqual(conflict.exception.code, "idempotency_conflict")

        other_project = self.registry.create_project("Other project", "project-key-000002")
        with self.assertRaises(DistributedError) as cross_project:
            self.registry.require_binding(
                str(other_project.project_id), self.device_id,
                str(self.binding.binding_id), now=1005,
            )
        self.assertEqual(cross_project.exception.code, "binding_not_found")
        expired = self.registry.create_binding(
            str(other_project.project_id), self.device_id, "Temporary", expires_at=1100, now=1000,
        )
        self.assertEqual(self.registry.list_bindings(str(other_project.project_id), now=1100)[0].status, "stale")
        with self.assertRaises(DistributedError) as stale:
            self.registry.require_binding(
                str(other_project.project_id), self.device_id, str(expired.binding_id), now=1100,
            )
        self.assertEqual(stale.exception.code, "binding_stale")

    def test_snapshot_upload_integrity_privacy_and_index_adapter(self) -> None:
        now = int(time.time())
        execution_marker = self.root / "source-was-executed"
        source = (
            "def useful_symbol():\n"
            "    return 'evidence is immutable'\n"
            f"open({str(execution_marker)!r}, 'w').write('bad')\n"
        ).encode()
        manifest = [{
            "path": "src/example.py",
            "file_type": "regular",
            "size_bytes": len(source),
            "sha256": hashlib.sha256(source).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id),
            str(self.binding.binding_id), manifest,
            idempotency_key="snapshot-upload-key-0001", now=now,
        )
        upload_id = str(upload["upload_id"])
        duplicate_upload = self.snapshots.begin(
            self.principal, str(self.project.project_id),
            str(self.binding.binding_id), manifest,
            idempotency_key="snapshot-upload-key-0001", now=now,
        )
        self.assertEqual(duplicate_upload["upload_id"], upload_id)
        self.assertTrue(duplicate_upload["reused"])
        chunk_size = self.snapshots.limits.max_chunk_bytes
        for index, offset in enumerate(range(0, len(source), chunk_size)):
            block = source[offset:offset + chunk_size]
            accepted = self.snapshots.accept_chunk(
                self.principal, upload_id, 0, index, block, now=now + 1,
            )
            self.assertFalse(accepted["duplicate"])
            self.assertTrue(self.snapshots.accept_chunk(
                self.principal, upload_id, 0, index, block, now=now + 1,
            )["duplicate"])
        committed = self.snapshots.commit(self.principal, upload_id, now=now + 2)
        self.assertEqual(committed["state"], "available")
        snapshot_id = str(committed["snapshot_id"])
        manifest_digest = hashlib.sha256(canonical_json(committed["manifest"])).hexdigest()
        self.assertEqual(manifest_digest, committed["manifest_digest"])
        source_adapter = self.snapshots.open_source(str(self.project.project_id), snapshot_id, now=now + 3)
        self.assertEqual(source_adapter.verify_indexed_sources(), {"verified_files": 1, "manifest_files": 1})
        query = source_adapter.query("find_symbol", {"name": "useful_symbol"})
        self.assertTrue(query["results"])
        context = source_adapter.build_context("Explain useful_symbol")
        self.assertTrue(any(item.path == "src/example.py" for item in context.items))
        source_path = source_adapter.root / "src" / "example.py"
        self.assertEqual(source_path.read_bytes(), source)
        self.assertFalse(source_path.stat().st_mode & 0o222)
        self.assertFalse(execution_marker.exists())
        snapshot_directory = self.snapshots.snapshots / snapshot_id
        self.assertFalse(snapshot_directory.stat().st_mode & 0o222)
        self.assertEqual(
            self.snapshots.snapshot_status(str(self.project.project_id), snapshot_id)["snapshot_id"],
            snapshot_id,
        )
        with self.assertRaises(DistributedError) as cross:
            self.snapshots.snapshot_status("f" * 32, snapshot_id)
        self.assertEqual(cross.exception.code, "snapshot_not_found")
        self.assertEqual(source_adapter.index.read_file_bytes("src/example.py"), source)

    def test_snapshot_context_can_feed_existing_planner_without_execution(self) -> None:
        now = int(time.time())
        goal = "Add bounded retry handling to Client.request"
        marker = self.root / "source-was-executed"
        source = (
            "class Client:\n"
            "    def request(self, url):\n"
            "        return url\n"
            f"open({str(marker)!r}, 'w').write('bad')\n"
        ).encode()
        original = self.root / "original.py"
        original.write_bytes(source)
        manifest = [{
            "path": "app/client.py", "file_type": "regular",
            "size_bytes": len(source), "sha256": hashlib.sha256(source).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        self.snapshots.accept_chunk(self.principal, upload["upload_id"], 0, 0, source, now=now + 1)
        snapshot = self.snapshots.commit(self.principal, upload["upload_id"], now=now + 2)
        adapter = self.snapshots.open_source(
            str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 3,
        )
        context = adapter.build_context(goal)
        provider = FakeProvider([json.dumps(make_plan())])
        request = PlanningRequest(
            goal, context, tuple(PlanOperation),
            PlanningWorkspace(adapter.root, adapter.index), "local-test-model",
        )
        result = asyncio.run(Planner(provider).plan(request))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.plan.goal, goal)
        self.assertEqual(provider.requests[0][2], [])
        self.assertTrue(any("return url" in message.content for message in provider.requests[0][1]))
        self.assertEqual(original.read_bytes(), source)
        self.assertEqual((adapter.root / "app" / "client.py").read_bytes(), source)
        self.assertFalse(marker.exists())
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM distributed_tasks").fetchone()[0], 0)

    def test_manifest_rejects_traversal_collisions_unsupported_and_oversize(self) -> None:
        def manifest(path: str, size: int = 0, file_type: str = "regular"):
            return [{
                "path": path,
                "file_type": file_type,
                "size_bytes": size,
                "sha256": hashlib.sha256(b"").hexdigest(),
            }]

        for path in (
            "../escape.py", "/absolute.py", "a\\b.py", "a//b.py",
            "C:/absolute.py", "src/CON.py", "src/invalid:name.py",
        ):
            with self.subTest(path=path), self.assertRaises(DistributedError):
                self.snapshots.begin(
                    self.principal, str(self.project.project_id),
                    str(self.binding.binding_id), manifest(path), now=1010,
                )
        with self.assertRaises(DistributedError) as collision:
            self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest("Src/File.py") + manifest("src/file.py"), now=1010,
            )
        self.assertEqual(collision.exception.code, "snapshot_path_collision")
        with self.assertRaises(DistributedError) as unicode_collision:
            self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest("café.py") + manifest("cafe\u0301.py"), now=1010,
            )
        self.assertEqual(unicode_collision.exception.code, "snapshot_path_collision")
        for unsupported in ("archive.zip", "image.png"):
            with self.subTest(path=unsupported), self.assertRaises(DistributedError):
                self.snapshots.begin(
                    self.principal, str(self.project.project_id),
                    str(self.binding.binding_id), manifest(unsupported), now=1010,
                )
        for excluded in (".env", "src/.env.production", ".git/config", "keys/id_rsa", "private.pem"):
            with self.subTest(path=excluded), self.assertRaises(DistributedError):
                self.snapshots.begin(
                    self.principal, str(self.project.project_id),
                    str(self.binding.binding_id), manifest(excluded), now=1010,
                )
        with self.assertRaises(DistributedError) as link:
            self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest("link.py", file_type="symlink"), now=1010,
            )
        self.assertEqual(link.exception.code, "snapshot_file_type_unsupported")
        with self.assertRaises(DistributedError):
            self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest("too-big.py", self.snapshots.limits.max_file_bytes + 1), now=1010,
            )

    def test_snapshot_tampering_incomplete_expiry_and_restart(self) -> None:
        now = int(time.time())
        content = b"def x():\n    return 1\n"
        entry = [{
            "path": "x.py", "file_type": "regular", "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            entry, now=now,
        )
        upload_id = str(upload["upload_id"])
        with self.assertRaises(DistributedError) as incomplete:
            self.snapshots.commit(self.principal, upload_id, now=now + 1)
        self.assertEqual(incomplete.exception.code, "snapshot_integrity_error")
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, content, now=now + 1)
        snapshot = self.snapshots.commit(self.principal, upload_id, now=now + 2)
        snapshot_id = str(snapshot["snapshot_id"])
        persisted_store = SnapshotStore(self.database, self.registry)
        persisted_store.initialize()
        self.assertEqual(
            persisted_store.snapshot_status(str(self.project.project_id), snapshot_id)["manifest_digest"],
            snapshot["manifest_digest"],
        )
        object_path = persisted_store.snapshots / snapshot_id / "objects" / "0000"
        os.chmod(object_path, 0o600)
        object_path.write_bytes(b"tampered")
        with self.assertRaises(DistributedError) as tampered:
            persisted_store.open_source(str(self.project.project_id), snapshot_id, now=now + 3)
        self.assertEqual(tampered.exception.code, "snapshot_integrity_error")
        with self.assertRaises(DistributedError) as expired:
            persisted_store.snapshot_status(str(self.project.project_id), snapshot_id, now=now + 31 * 86400)
        self.assertEqual(expired.exception.code, "snapshot_expired")

    def test_source_view_is_not_published_after_snapshot_expires(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 60, snapshot_id),
            )
        other_store = SnapshotStore(self.database, self.registry)
        materialize = self.snapshots._materialize_view

        def expire_before_publication(*args, **kwargs):
            other_store.expire(now + 61)
            return materialize(*args, **kwargs)

        with mock.patch.object(
            self.snapshots, "_materialize_view", side_effect=expire_before_publication,
        ):
            with self.assertRaises(DistributedError) as expired:
                self.snapshots.open_source(str(self.project.project_id), snapshot_id, now=now)
        self.assertEqual(expired.exception.code, "snapshot_expired")
        self.assertFalse(view.exists())
        self.assertFalse((self.snapshots.views / f".{snapshot_id}.tmp").exists())

    def test_source_view_staging_conflict_preserves_existing_data(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        self.snapshots._remove_tree(adapter.root)
        staging = self.snapshots.views / f".{snapshot_id}.tmp"
        staging.mkdir(mode=0o700)
        (staging / "src").mkdir(mode=0o700)
        existing = staging / "src" / "safe.py"
        existing.write_bytes(b"do not delete")

        with self.assertRaises(DistributedError) as conflict:
            self.snapshots.open_source(str(self.project.project_id), snapshot_id)
        self.assertEqual(conflict.exception.code, "snapshot_view_recovery_required")
        self.assertTrue(existing.exists())
        self.assertEqual(existing.read_bytes(), b"do not delete")

    def test_source_view_publication_preserves_racing_empty_destination(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        publish = self.snapshots._publish_directory
        created: list[tuple[int, int]] = []

        def collide(source, destination, *, view):
            destination.mkdir(mode=0o700)
            info = destination.lstat()
            created.append((info.st_dev, info.st_ino))
            publish(source, destination, view=view)

        with mock.patch.object(self.snapshots, "_publish_directory", side_effect=collide):
            with self.assertRaises(DistributedError):
                self.snapshots.open_source(str(self.project.project_id), snapshot_id)
        info = view.lstat()
        self.assertEqual((info.st_dev, info.st_ino), created[0])

    def test_snapshot_publication_fails_closed_when_no_replace_is_unavailable(self) -> None:
        source = self.snapshots.views / ".stage"
        destination = self.snapshots.views / "destination"
        source.mkdir(mode=0o700)
        library = mock.Mock()
        library.renameat2.return_value = -1
        with (
            mock.patch("synai.web.snapshots.ctypes.CDLL", return_value=library),
            mock.patch("synai.web.snapshots.ctypes.get_errno", return_value=errno.ENOSYS),
        ):
            with self.assertRaises(DistributedError) as unavailable:
                self.snapshots._publish_directory(source, destination, view=True)
        self.assertEqual(unavailable.exception.code, "snapshot_publication_unavailable")
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_source_view_expiry_during_materialization_cleans_staging(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 60, snapshot_id),
            )
        clock = now
        write = self.snapshots._write_all

        def write_and_expire(descriptor, data):
            nonlocal clock
            write(descriptor, data)
            clock = now + 61

        with (
            mock.patch("synai.web.snapshots.time.time", side_effect=lambda: clock),
            mock.patch.object(self.snapshots, "_write_all", side_effect=write_and_expire),
        ):
            with self.assertRaises(DistributedError) as expired:
                self.snapshots.open_source(str(self.project.project_id), snapshot_id, now=now)
        self.assertEqual(expired.exception.code, "snapshot_expired")
        self.assertFalse(view.exists())
        self.assertFalse((self.snapshots.views / f".{snapshot_id}.tmp").exists())

    def test_source_view_publication_serializes_expiry_across_processes(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 60, snapshot_id),
            )
        context = multiprocessing.get_context("spawn")
        started, finished = context.Event(), context.Event()
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(
            target=_expire_in_process,
            args=(str(self.database.storage.root), now + 61, started, finished, sender),
        )
        writing, release = threading.Event(), threading.Event()
        write = self.snapshots._write_all

        def pause_write(descriptor, data):
            writing.set()
            if not release.wait(5):
                raise TimeoutError("Source view write was not released")
            write(descriptor, data)

        with ThreadPoolExecutor(max_workers=1) as executor:
            try:
                with mock.patch.object(self.snapshots, "_write_all", side_effect=pause_write):
                    opening = executor.submit(
                        self.snapshots.open_source, str(self.project.project_id), snapshot_id,
                    )
                    self.assertTrue(writing.wait(5))
                    process.start()
                    sender.close()
                    self.assertTrue(started.wait(5))
                    self.assertFalse(finished.wait(0.2))
                    release.set()
                    try:
                        source = opening.result(timeout=5)
                    except DistributedError as exc:
                        self.assertIn(exc.code, {"snapshot_expired", "snapshot_integrity_error"})
                    else:
                        source.close()
                self.assertTrue(receiver.poll(5))
                self.assertEqual(receiver.recv()[0], "ok")
                process.join(5)
                self.assertEqual(process.exitcode, 0)
                self.assertFalse(view.exists())
            finally:
                release.set()
                if process.is_alive():
                    process.terminate()
                    process.join(5)
                receiver.close()

    def test_source_view_crash_recovery_removes_only_journaled_staging(self) -> None:
        context = multiprocessing.get_context("spawn")
        for boundary, exit_code in (("writing", 71), ("renamed", 72)):
            with self.subTest(boundary=boundary):
                adapter = self.open_test_snapshot(b"pass")
                snapshot_id = str(adapter.status["snapshot_id"])
                view = adapter.root
                adapter.close()
                self.snapshots._remove_tree(view)
                unrelated = self.snapshots.views / f"unrelated-{boundary}"
                unrelated.write_bytes(b"preserve")
                process = context.Process(
                    target=_crash_view_in_process,
                    args=(str(self.database.storage.root), str(self.project.project_id), snapshot_id, boundary),
                )
                try:
                    process.start()
                    process.join(10)
                    self.assertEqual(process.exitcode, exit_code)
                finally:
                    if process.is_alive():
                        process.terminate()
                        process.join(5)
                with self.database.connect() as connection:
                    row = connection.execute(
                        "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?",
                        (snapshot_id,),
                    ).fetchone()
                self.assertIsNotNone(row)
                staging = self.snapshots.views / f".{snapshot_id}.{row['token']}.tmp"
                self.assertEqual(staging.exists(), boundary == "writing")
                self.assertEqual(view.exists(), boundary == "renamed")

                restarted = SnapshotStore(self.database, self.registry)
                restarted.initialize()
                self.assertFalse(staging.exists())
                self.assertEqual(unrelated.read_bytes(), b"preserve")
                with self.database.connect() as connection:
                    self.assertIsNone(connection.execute(
                        "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?",
                        (snapshot_id,),
                    ).fetchone())
                with restarted.open_source(str(self.project.project_id), snapshot_id) as recovered:
                    self.assertEqual(recovered.index.read_source("src/safe.py").text, "pass")

    def test_source_view_recovery_preserves_replaced_staging(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        process = multiprocessing.get_context("spawn").Process(
            target=_crash_view_in_process,
            args=(str(self.database.storage.root), str(self.project.project_id), snapshot_id, "writing"),
        )
        try:
            process.start()
            process.join(10)
            self.assertEqual(process.exitcode, 71)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        staging = self.snapshots.views / f".{snapshot_id}.{row['token']}.tmp"
        original = self.snapshots.views / f"preserved-{snapshot_id}"
        staging.rename(original)
        staging.mkdir(mode=0o700)
        sentinel = staging / "unowned.txt"
        sentinel.write_bytes(b"preserve")

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.cleanup()
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")
        self.assertTrue(original.exists())

    def test_source_view_recovery_preserves_unknown_staging_entries(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        process = multiprocessing.get_context("spawn").Process(
            target=_crash_view_in_process,
            args=(str(self.database.storage.root), str(self.project.project_id), snapshot_id, "writing"),
        )
        try:
            process.start()
            process.join(10)
            self.assertEqual(process.exitcode, 71)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        staging = self.snapshots.views / f".{snapshot_id}.{row['token']}.tmp"
        sentinel = staging / "unowned.txt"
        sentinel.write_bytes(b"preserve")

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.cleanup()
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_source_view_recovery_does_not_publish_after_deadline(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        digest = str(adapter.status["manifest_digest"])
        view = adapter.root
        adapter.close()
        info = view.lstat()
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 1, snapshot_id),
            )
            connection.execute("DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,))
            connection.execute(
                "INSERT INTO snapshot_view_staging "
                "(snapshot_id, token, manifest_digest, staging_device, staging_inode) "
                "VALUES (?, ?, ?, ?, ?)",
                (snapshot_id, "a" * 32, digest, str(info.st_dev), str(info.st_ino)),
            )
        with mock.patch("synai.web.snapshots.time.time", return_value=now + 2):
            with self.assertRaises(DistributedError) as expired:
                self.snapshots.open_source(str(self.project.project_id), snapshot_id, now=now)
        self.assertEqual(expired.exception.code, "snapshot_expired")
        self.assertFalse(view.exists())
        with self.database.connect() as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone())

    def test_source_view_recovery_preserves_expired_active_task_snapshot(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        contract = self.registry.create_disabled_task_contract(
            str(self.project.project_id), snapshot_id, ("repository-index",),
        )
        adapter.close()
        self.snapshots._remove_tree(view)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = 0 WHERE snapshot_id = ?", (snapshot_id,),
            )
            connection.execute(
                "UPDATE distributed_tasks SET state = 'claimed', execution_target = ?, "
                "execution_claim = ?, fencing_generation = 4 WHERE task_id = ?",
                ("test-target", "test-claim", str(contract.task_id)),
            )
        process = multiprocessing.get_context("spawn").Process(
            target=_crash_view_in_process,
            args=(str(self.database.storage.root), str(self.project.project_id), snapshot_id, "renamed"),
        )
        try:
            process.start()
            process.join(10)
            self.assertEqual(process.exitcode, 72)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
        restarted = SnapshotStore(self.database, self.registry)
        restarted.initialize()
        with restarted.open_source(str(self.project.project_id), snapshot_id) as recovered:
            self.assertEqual(recovered.index.read_source("src/safe.py").text, "pass")
        with self.database.connect() as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone())

    def test_source_view_preserved_when_publication_commit_is_uncertain(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        original_connect = self.database.connect

        @contextlib.contextmanager
        def uncertain_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        connection.commit()
                        if view.exists() and connection.execute(
                            "SELECT 1 FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
                        ).fetchone() and not connection.execute(
                            "SELECT 1 FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
                        ).fetchone():
                            raise sqlite3.OperationalError("injected post-commit uncertainty")

                yield ConnectionProxy()

        with mock.patch.object(self.database, "connect", side_effect=uncertain_connect):
            with self.assertRaises(sqlite3.OperationalError):
                self.snapshots.open_source(str(self.project.project_id), snapshot_id)
        self.assertEqual((view / "src" / "safe.py").read_bytes(), b"pass")
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as recovered:
            self.assertEqual(recovered.index.read_source("src/safe.py").text, "pass")

    def test_source_view_not_published_if_deadline_passes_during_commit(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 1, snapshot_id),
            )
        clock = now
        original_connect = self.database.connect

        @contextlib.contextmanager
        def delayed_commit():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        nonlocal clock
                        connection.commit()
                        if view.exists() and connection.execute(
                            "SELECT 1 FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
                        ).fetchone() and not connection.execute(
                            "SELECT 1 FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
                        ).fetchone():
                            clock = now + 2

                yield ConnectionProxy()

        with (
            mock.patch.object(self.database, "connect", side_effect=delayed_commit),
            mock.patch("synai.web.snapshots.time.time", side_effect=lambda: clock),
        ):
            with self.assertRaises(DistributedError) as expired:
                self.snapshots.open_source(str(self.project.project_id), snapshot_id, now=now)
        self.assertEqual(expired.exception.code, "snapshot_expired")
        self.assertFalse(view.exists())
        with self.database.connect() as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone())

    def test_view_and_snapshot_directories_are_synced_bottom_up(self) -> None:
        self.assert_publication_sync_order()

    def test_publication_sync_order_ignores_earlier_root_sync(self) -> None:
        write = self.snapshots._write_snapshot_tree

        def presync(staging, files, manifest, entries):
            self.snapshots._fsync_directory(staging)
            write(staging, files, manifest, entries)

        with mock.patch.object(self.snapshots, "_write_snapshot_tree", side_effect=presync):
            self.assert_publication_sync_order()

    def test_publication_sync_order_detects_parent_before_child(self) -> None:
        seal = self.snapshots._seal_owned_directory
        for target_view in (False, True):
            with self.subTest(view=target_view):
                def root_first(root, identity, recorded, *, view):
                    if view != target_view:
                        return seal(root, identity, recorded, view=view)
                    self.snapshots._fsync_directory(root)
                    fsync = os.fsync

                    def omit_late_root_sync(descriptor):
                        info = os.fstat(descriptor)
                        if (info.st_dev, info.st_ino) != (identity.st_dev, identity.st_ino):
                            fsync(descriptor)

                    with mock.patch("synai.web.snapshots.os.fsync", side_effect=omit_late_root_sync):
                        seal(root, identity, recorded, view=view)

                with mock.patch.object(self.snapshots, "_seal_owned_directory", side_effect=root_first):
                    with self.assertRaisesRegex(AssertionError, "child must be synced before root"):
                        self.assert_publication_sync_order()

    def assert_publication_sync_order(self) -> None:
        synced: list[tuple[int, int]] = []
        boundaries: dict[Path, int] = {}
        publications: list[tuple[int, tuple[int, int]]] = []
        fsync = os.fsync
        seal = self.snapshots._seal_owned_directory
        publish = self.snapshots._publish_directory

        def capture(descriptor):
            fsync(descriptor)
            info = os.fstat(descriptor)
            if stat.S_ISDIR(info.st_mode):
                synced.append((info.st_dev, info.st_ino))

        def capture_seal(root, identity, recorded, *, view):
            boundaries[root] = len(synced)
            seal(root, identity, recorded, view=view)

        def capture_publication(source, destination, *, view):
            stage = synced[boundaries[source]:]
            root = source.stat()
            root_position = stage.index((root.st_dev, root.st_ino))
            children = [path for path in source.rglob("*") if path.is_dir()]
            self.assertTrue(children, "Fixture must exercise a child directory")
            for child in children:
                info = child.stat()
                self.assertLess(
                    stage.index((info.st_dev, info.st_ino)), root_position,
                    "child must be synced before root at publication",
                )
            publish(source, destination, view=view)
            parent = destination.parent.stat()
            publications.append((len(synced), (parent.st_dev, parent.st_ino)))

        with (
            mock.patch("synai.web.snapshots.os.fsync", side_effect=capture),
            mock.patch.object(self.snapshots, "_seal_owned_directory", side_effect=capture_seal),
            mock.patch.object(self.snapshots, "_publish_directory", side_effect=capture_publication),
        ):
            adapter = self.open_test_snapshot(b"pass")
        adapter.close()
        self.assertEqual(len(publications), 2, "Both snapshot and view must be published")
        for boundary, parent in publications:
            self.assertIn(parent, synced[boundary:], "Publication parent must be synced after rename")

    def test_snapshot_view_recovers_at_maximum_file_count(self) -> None:
        digest = hashlib.sha256(b"").hexdigest()
        manifest = [
            {"path": f"src/{index:04d}.txt", "file_type": "regular", "size_bytes": 0, "sha256": digest}
            for index in range(self.snapshots.limits.max_files)
        ]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id), manifest,
        )
        snapshot = self.snapshots.commit(self.principal, str(upload["upload_id"]))
        snapshot_id = str(snapshot["snapshot_id"])
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as source:
            self.assertEqual(source.index.read_file_bytes("src/0499.txt"), b"")
        with self.database.connect() as connection:
            count = connection.execute(
                "SELECT count(*) FROM snapshot_view_entries WHERE snapshot_id = ? AND kind = 'file'",
                (snapshot_id,),
            ).fetchone()[0]
            self.assertEqual(count, self.snapshots.limits.max_files)
        restarted = SnapshotStore(self.database, self.registry)
        restarted.initialize()
        with restarted.open_source(str(self.project.project_id), snapshot_id) as recovered:
            self.assertEqual(recovered.index.read_file_bytes("src/0499.txt"), b"")

    def test_view_sealing_does_not_follow_replaced_directory(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        sentinel = outside / "sentinel"
        sentinel.write_bytes(b"preserve")
        verify = self.snapshots._verify_source_view

        def replace_after_verification(root, manifest, cancellation=None):
            result = verify(root, manifest, cancellation)
            if root.name.startswith("."):
                directory = root / "src"
                directory.rename(self.root / "saved-view-directory")
                directory.symlink_to(outside, target_is_directory=True)
            return result

        with mock.patch.object(
            self.snapshots, "_verify_source_view", side_effect=replace_after_verification,
        ):
            with self.assertRaises(DistributedError):
                self.snapshots.open_source(str(self.project.project_id), snapshot_id)
        self.assertFalse(view.exists())
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o700)
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_source_view_recovery_preserves_replaced_expected_staging_file(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        process = multiprocessing.get_context("spawn").Process(
            target=_crash_view_in_process,
            args=(str(self.database.storage.root), str(self.project.project_id), snapshot_id, "writing"),
        )
        try:
            process.start()
            process.join(10)
            self.assertEqual(process.exitcode, 71)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
        with self.database.connect() as connection:
            token = connection.execute(
                "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone()["token"]
        staging = self.snapshots.views / f".{snapshot_id}.{token}.tmp"
        source = staging / "src" / "safe.py"
        original = self.root / "original-staging-source.py"
        source.rename(original)
        source.write_bytes(b"p")
        source.chmod(0o600)
        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.cleanup()
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(source.read_bytes(), b"p")
        self.assertEqual(original.read_bytes(), b"p")

    def test_source_view_lock_wait_can_be_cancelled(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        other = SnapshotStore(self.database, self.registry)
        for store in (self.snapshots, other):
            with self.subTest(same_store=store is self.snapshots):
                entered, cancelled = threading.Event(), threading.Event()
                acquire = store._view_lifecycle_lock

                def announced(*args, **kwargs):
                    entered.set()
                    return acquire(*args, **kwargs)

                with ThreadPoolExecutor(max_workers=1) as executor:
                    with self.snapshots._view_lifecycle_lock(), mock.patch.object(
                        store, "_view_lifecycle_lock", side_effect=announced,
                    ):
                        opening = executor.submit(
                            store.open_source, str(self.project.project_id), snapshot_id,
                            cancellation=cancelled,
                        )
                        self.assertTrue(entered.wait(2))
                        cancelled.set()
                        with self.assertRaises(InterruptedError):
                            opening.result(timeout=1)

    def test_expiry_preserves_replaced_expected_view_file(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        view = adapter.root
        adapter.close()
        source = view / "src" / "safe.py"
        source.parent.chmod(0o700)
        original = self.root / "original-source.py"
        source.rename(original)
        source.write_bytes(b"pass")
        source.chmod(0o600)
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.expire(now=int(time.time()) + self.snapshots.limits.retention_seconds + 10)
        self.assertEqual(source.read_bytes(), b"pass")
        self.assertEqual(original.read_bytes(), b"pass")

    def test_uncommitted_chunk_quarantine_allows_unrelated_uploads(self) -> None:
        now = int(time.time())
        manifest = [{
            "path": "pending.py", "file_type": "regular", "size_bytes": 4,
            "sha256": hashlib.sha256(b"pass").hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        upload_id = str(upload["upload_id"])
        write = self.snapshots._write_chunk

        def write_then_fail(path, data, offset, identity):
            write(path, data, offset, identity)
            raise OSError("injected crash after chunk fsync")

        with mock.patch.object(self.snapshots, "_write_chunk", side_effect=write_then_fail):
            with self.assertRaises(OSError):
                self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, b"pass", now=now)
        later = now + self.snapshots.limits.upload_deadline_seconds + 1
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.cleanup(now=later)
        self.assertEqual(
            (self.snapshots.uploads / upload_id / "file-0000.part").read_bytes(), b"pass",
        )
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            later = self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest, now=later,
            )
        self.assertNotEqual(later["upload_id"], upload_id)

    def test_unowned_legacy_view_does_not_block_restart(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        with self.database.connect() as connection:
            connection.execute("DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,))
        now = int(time.time()) + self.snapshots.limits.retention_seconds + 10
        with mock.patch("synai.web.snapshots.time.time", return_value=now):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                SnapshotStore(self.database, self.registry).initialize()
        self.assertEqual((view / "src" / "safe.py").read_bytes(), b"pass")

    def test_source_view_reservation_is_not_recovered_while_active(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        other_database = MetadataDatabase(self.database.storage.root)
        other_store = SnapshotStore(other_database, DistributedRegistry(other_database))
        reserved, release, cleanup_started, cleanup_finished = (
            threading.Event() for _ in range(4)
        )
        original_connect = self.database.connect

        @contextlib.contextmanager
        def delayed_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        connection.commit()
                        if not reserved.is_set() and connection.execute(
                            "SELECT 1 FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
                        ).fetchone():
                            reserved.set()
                            if not release.wait(5):
                                raise TimeoutError("Source view reservation was not released")

                yield ConnectionProxy()

        def cleanup_other():
            cleanup_started.set()
            try:
                other_store.cleanup()
            finally:
                cleanup_finished.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            try:
                with mock.patch.object(self.database, "connect", side_effect=delayed_connect):
                    opening = executor.submit(
                        self.snapshots.open_source, str(self.project.project_id), snapshot_id,
                    )
                    self.assertTrue(reserved.wait(5))
                    cleanup = executor.submit(cleanup_other)
                    self.assertTrue(cleanup_started.wait(5))
                    self.assertFalse(cleanup_finished.wait(0.2))
                    release.set()
                    source = opening.result(timeout=5)
                    source.close()
                    cleanup.result(timeout=5)
            finally:
                release.set()

    def test_source_view_recovery_preserves_unconfirmed_staging(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        digest = str(adapter.status["manifest_digest"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        token = "a" * 32
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO snapshot_view_staging(snapshot_id, token, manifest_digest) VALUES (?, ?, ?)",
                (snapshot_id, token, digest),
            )
        staging = self.snapshots.views / f".{snapshot_id}.{token}.tmp"
        staging.mkdir(mode=0o700)
        sentinel = staging / "unowned.txt"
        sentinel.write_bytes(b"preserve")

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.cleanup()
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_cleanup_preserves_unrecorded_snapshot_storage(self) -> None:
        sentinels = []
        for root in (self.snapshots.uploads, self.snapshots.snapshots):
            unknown = root / "operator-data"
            unknown.mkdir(mode=0o700)
            sentinel = unknown / "keep.txt"
            sentinel.write_bytes(b"preserve")
            sentinels.append(sentinel)
        self.snapshots.cleanup()
        for sentinel in sentinels:
            self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_expiry_preserves_replaced_source_view(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        original = self.snapshots.views / f"preserved-{snapshot_id}"
        view.rename(original)
        view.mkdir(mode=0o700)
        sentinel = view / "unowned.txt"
        sentinel.write_bytes(b"preserve")
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now)
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")
        self.assertTrue(original.exists())

    def test_expiry_reclaims_verified_source_view(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )
        self.snapshots.expire(now)
        self.assertFalse(view.exists())
        with self.database.connect() as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone())

    def test_expiry_preserves_unknown_files_in_source_view(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        view.chmod(0o700)
        sentinel = view / "unowned.txt"
        sentinel.write_bytes(b"preserve")
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now)
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_expiry_preserves_unknown_upload_entries(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        directory = self.snapshots.uploads / str(upload["upload_id"])
        sentinel = directory / "unowned.txt"
        sentinel.write_bytes(b"preserve")

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now + self.snapshots.limits.upload_deadline_seconds + 1)
        self.assertIn("snapshot_storage_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_snapshot_commit_preserves_unknown_upload_entries(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        upload_id = str(upload["upload_id"])
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
        sentinel = self.snapshots.uploads / upload_id / "unowned.txt"
        sentinel.write_bytes(b"preserve")
        with self.assertRaises(DistributedError) as conflict:
            self.snapshots.commit(self.principal, upload_id, now=now)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        self.assertEqual(sentinel.read_bytes(), b"preserve")
        self.assertEqual(self.snapshots.upload_status(self.principal, upload_id, now=now)["state"], "receiving")

    def test_upload_begin_preserves_existing_directory_on_collision(self) -> None:
        upload_id = "b" * 32
        directory = self.snapshots.uploads / upload_id
        directory.mkdir(mode=0o700)
        sentinel = directory / "file-0000.part"
        sentinel.write_bytes(b"preserve")
        sentinel.chmod(0o600)
        with mock.patch("synai.web.snapshots.os.urandom", return_value=bytes.fromhex(upload_id)):
            with self.assertRaises(DistributedError):
                self.snapshots.begin(
                    self.principal, str(self.project.project_id), str(self.binding.binding_id),
                    [{
                        "path": "pending.py", "file_type": "regular", "size_bytes": 4,
                        "sha256": hashlib.sha256(b"pass").hexdigest(),
                    }],
                    idempotency_key="unique-test-key-0001",
                )
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_upload_begin_preserves_data_when_commit_result_is_uncertain(self) -> None:
        upload_id = "c" * 32
        original_connect = self.database.connect

        @contextlib.contextmanager
        def uncertain_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        connection.commit()
                        if connection.execute(
                            "SELECT 1 FROM snapshot_uploads WHERE upload_id = ?", (upload_id,),
                        ).fetchone():
                            raise sqlite3.OperationalError("injected post-commit uncertainty")

                yield ConnectionProxy()

        manifest = [{
            "path": "pending.py", "file_type": "regular", "size_bytes": 4,
            "sha256": hashlib.sha256(b"pass").hexdigest(),
        }]
        key = "uncertain-upload-key"
        with (
            mock.patch.object(self.database, "connect", side_effect=uncertain_connect),
            mock.patch("synai.web.snapshots.os.urandom", return_value=bytes.fromhex(upload_id)),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                self.snapshots.begin(
                    self.principal, str(self.project.project_id), str(self.binding.binding_id),
                    manifest, idempotency_key=key,
                )
        self.assertTrue((self.snapshots.uploads / upload_id / "file-0000.part").exists())
        retried = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, idempotency_key=key,
        )
        self.assertEqual(retried["upload_id"], upload_id)
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, b"pass")
        committed = self.snapshots.commit(self.principal, upload_id)
        self.assertEqual(committed["state"], "available")

    def test_snapshot_commit_preserves_replaced_expected_upload_file(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        upload_id = str(upload["upload_id"])
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
        path = self.snapshots.uploads / upload_id / "file-0000.part"
        original = self.root / "original-upload.part"
        path.rename(original)
        path.write_bytes(data)
        path.chmod(0o600)
        with self.assertRaises(DistributedError) as conflict:
            self.snapshots.commit(self.principal, upload_id, now=now)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(original.read_bytes(), data)

    def test_missing_owned_upload_file_is_not_recreated(self) -> None:
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": 4,
                "sha256": hashlib.sha256(b"pass").hexdigest(),
            }],
        )
        upload_id = str(upload["upload_id"])
        path = self.snapshots.uploads / upload_id / "file-0000.part"
        path.unlink()
        with self.assertRaises(DistributedError) as conflict:
            self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, b"pass")
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        self.assertFalse(path.exists())

    def test_snapshot_commit_preserves_unowned_destination(self) -> None:
        now = int(time.time())
        data = b"pass"
        for kind, snapshot_id in (("staging", "a" * 32), ("final", "b" * 32)):
            with self.subTest(kind=kind):
                upload = self.snapshots.begin(
                    self.principal, str(self.project.project_id), str(self.binding.binding_id),
                    [{
                        "path": f"{kind}.py", "file_type": "regular", "size_bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }],
                    now=now,
                )
                upload_id = str(upload["upload_id"])
                self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
                name = f".{snapshot_id}.tmp" if kind == "staging" else snapshot_id
                directory = self.snapshots.snapshots / name
                directory.mkdir(mode=0o700)
                sentinel = directory / "unowned.txt"
                sentinel.write_bytes(b"preserve")
                with mock.patch("synai.web.snapshots.os.urandom", return_value=bytes.fromhex(snapshot_id)):
                    with self.assertRaises(DistributedError) as conflict:
                        self.snapshots.commit(self.principal, upload_id, now=now)
                self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
                self.assertEqual(sentinel.read_bytes(), b"preserve")
                self.assertEqual(
                    self.snapshots.upload_status(self.principal, upload_id, now=now)["state"],
                    "receiving",
                )
                directory.rename(self.root / f"preserved-{kind}")

    def test_snapshot_commit_preserves_racing_empty_destination(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        upload_id = str(upload["upload_id"])
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
        publish = self.snapshots._publish_directory
        created: list[tuple[Path, int, int]] = []

        def collide(source, destination, *, view):
            destination.mkdir(mode=0o700)
            info = destination.lstat()
            created.append((destination, info.st_dev, info.st_ino))
            publish(source, destination, view=view)

        with mock.patch.object(self.snapshots, "_publish_directory", side_effect=collide):
            with self.assertRaises(DistributedError) as conflict:
                self.snapshots.commit(self.principal, upload_id, now=now)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        destination, device, inode = created[0]
        info = destination.lstat()
        self.assertEqual((info.st_dev, info.st_ino), (device, inode))
        self.assertEqual(self.snapshots.upload_status(self.principal, upload_id, now=now)["state"], "receiving")

    def test_snapshot_commit_preserves_data_when_commit_result_is_uncertain(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        upload_id = str(upload["upload_id"])
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
        original_connect = self.database.connect

        @contextlib.contextmanager
        def uncertain_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        connection.commit()
                        row = connection.execute(
                            "SELECT state FROM snapshot_uploads WHERE upload_id = ?", (upload_id,),
                        ).fetchone()
                        if row is not None and row["state"] == "committed":
                            raise sqlite3.OperationalError("injected post-commit uncertainty")

                yield ConnectionProxy()

        with mock.patch.object(self.database, "connect", side_effect=uncertain_connect):
            with self.assertRaises(sqlite3.OperationalError):
                self.snapshots.commit(self.principal, upload_id, now=now)
        status = self.snapshots.upload_status(self.principal, upload_id, now=now)
        self.assertEqual(status["state"], "committed")
        snapshot_id = str(status["snapshot_id"])
        self.assertEqual(
            (self.snapshots.snapshots / snapshot_id / "objects" / "0000").read_bytes(), data,
        )
        committed = self.snapshots.commit(self.principal, upload_id, now=now)
        self.assertEqual(committed["snapshot_id"], snapshot_id)

    def _crash_commit_after_publication(self, data: bytes, now: int) -> str:
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }],
            now=now,
        )
        upload_id = str(upload["upload_id"])
        self.snapshots.accept_chunk(self.principal, upload_id, 0, 0, data, now=now)
        process = multiprocessing.get_context("spawn").Process(
            target=_crash_commit_in_process,
            args=(str(self.database.storage.root), self.principal, upload_id),
        )
        try:
            process.start()
            process.join(10)
            self.assertEqual(process.exitcode, 73)
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
        return upload_id

    def test_interrupted_snapshot_commit_is_recovered_from_journal(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload_id = self._crash_commit_after_publication(data, now)
        orphan = next(self.snapshots.snapshots.iterdir())
        self.assertEqual((orphan / "objects" / "0000").read_bytes(), data)
        restarted = SnapshotStore(self.database, self.registry)
        restarted.initialize()
        self.assertEqual(list(restarted.snapshots.iterdir()), [])
        with self.database.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM snapshot_commit_journal").fetchone()[0], 0,
            )
        self.assertEqual(restarted.upload_status(self.principal, upload_id, now=now)["state"], "receiving")
        snapshot = restarted.commit(self.principal, upload_id, now=now)
        self.assertEqual(snapshot["total_bytes"], len(data))

    def test_unjournaled_commit_orphan_is_quarantined(self) -> None:
        now = int(time.time())
        data = b"pass"
        upload_id = self._crash_commit_after_publication(data, now)
        orphan = next(self.snapshots.snapshots.iterdir())
        with self.database.connect() as connection:
            # Simulate a pre-journal (legacy) crash leaving no durable ownership evidence.
            connection.execute("DELETE FROM snapshot_storage_entries WHERE owner_type = 'commit'")
            connection.execute("DELETE FROM snapshot_commit_journal")
            connection.execute("UPDATE snapshot_uploads SET state = 'receiving' WHERE upload_id = ?", (upload_id,))
        restarted = SnapshotStore(self.database, self.registry)
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            restarted.initialize()
        with self.assertRaises(DistributedError) as conflict:
            restarted.commit(self.principal, upload_id, now=now)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        self.assertEqual((orphan / "objects" / "0000").read_bytes(), data)
        self.assertEqual(restarted.upload_status(self.principal, upload_id, now=now)["state"], "receiving")

    def test_quarantined_uploads_remain_reserved_for_capacity(self) -> None:
        self.snapshots.limits = replace(
            self.snapshots.limits, max_temporary_bytes=8, max_storage_bytes=16,
        )
        now = int(time.time())
        manifest = [{
            "path": "pending.py", "file_type": "regular", "size_bytes": 4,
            "sha256": hashlib.sha256(b"pass").hexdigest(),
        }]
        first = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        upload_id = str(first["upload_id"])
        path = self.snapshots.uploads / upload_id / "file-0000.part"
        path.write_bytes(b"pass")
        later = now + self.snapshots.limits.upload_deadline_seconds + 1
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            second = self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                manifest, now=later,
            )
        self.assertNotEqual(second["upload_id"], upload_id)
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            with self.assertRaises(DistributedError) as full:
                self.snapshots.begin(
                    self.principal, str(self.project.project_id), str(self.binding.binding_id),
                    [{
                        "path": "tiny.py", "file_type": "regular", "size_bytes": 1,
                        "sha256": hashlib.sha256(b"x").hexdigest(),
                    }],
                    now=later,
                )
        self.assertEqual(full.exception.code, "temporary_storage_full")
        self.assertEqual(path.read_bytes(), b"pass")

    def test_expiry_checks_partial_upload_bytes_before_removal(self) -> None:
        now = int(time.time())
        self.snapshots.limits = replace(self.snapshots.limits, max_chunk_bytes=4)
        data = b"abcdefgh"
        manifest = [{
            "path": "pending.py", "file_type": "regular", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        first = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        self.snapshots.accept_chunk(self.principal, str(first["upload_id"]), 0, 0, data[:4], now=now)
        first_path = self.snapshots.uploads / str(first["upload_id"])
        later = now + self.snapshots.limits.upload_deadline_seconds + 1
        self.snapshots.expire(later)
        self.assertFalse(first_path.exists())

        second = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=later,
        )
        self.snapshots.accept_chunk(self.principal, str(second["upload_id"]), 0, 0, data[:4], now=later)
        changed = self.snapshots.uploads / str(second["upload_id"]) / "file-0000.part"
        changed.write_bytes(b"xxxx")
        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(later + self.snapshots.limits.upload_deadline_seconds + 1)
        self.assertIn("snapshot_storage_recovery_required", "\n".join(logs.output))
        self.assertEqual(changed.read_bytes(), b"xxxx")

    def test_expiry_preserves_unknown_snapshot_entries(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        directory = self.snapshots.snapshots / snapshot_id
        directory.chmod(0o700)
        sentinel = directory / "unowned.txt"
        sentinel.write_bytes(b"preserve")
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now)
        self.assertIn("snapshot_storage_recovery_required", "\n".join(logs.output))
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_expiry_preserves_changed_snapshot_object(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        stored = self.snapshots.snapshots / snapshot_id / "objects" / "0000"
        stored.chmod(0o600)
        stored.write_bytes(b"xxxx")
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )

        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now)
        self.assertIn("snapshot_storage_recovery_required", "\n".join(logs.output))
        self.assertEqual(stored.read_bytes(), b"xxxx")

    def test_expiry_preserves_replaced_expected_snapshot_object(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        stored = self.snapshots.snapshots / snapshot_id / "objects" / "0000"
        stored.parent.chmod(0o700)
        original = self.root / "original-object"
        stored.rename(original)
        stored.write_bytes(b"pass")
        stored.chmod(0o600)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = 0 WHERE snapshot_id = ?",
                (snapshot_id,),
            )
        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire()
        self.assertIn("snapshot_storage_recovery_required", "\n".join(logs.output))
        self.assertEqual(stored.read_bytes(), b"pass")
        self.assertEqual(original.read_bytes(), b"pass")

    def test_expiry_resumes_owned_cleanup_after_process_death(self) -> None:
        context = multiprocessing.get_context("spawn")
        for boundary in ("safe.py", "0000"):
            with self.subTest(boundary=boundary):
                adapter = self.open_test_snapshot(b"pass")
                snapshot_id = str(adapter.status["snapshot_id"])
                view = adapter.root
                committed = self.snapshots.snapshots / snapshot_id
                adapter.close()
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE immutable_snapshots SET expires_at = 0 WHERE snapshot_id = ?",
                        (snapshot_id,),
                    )
                process = context.Process(
                    target=_crash_expiry_in_process,
                    args=(str(self.database.storage.root), boundary),
                )
                try:
                    process.start()
                    process.join(10)
                    self.assertEqual(process.exitcode, 74)
                finally:
                    if process.is_alive():
                        process.terminate()
                        process.join(5)
                restarted = SnapshotStore(self.database, self.registry)
                restarted.initialize()
                self.assertFalse(view.exists())
                self.assertFalse(committed.exists())
                with self.database.connect() as connection:
                    self.assertEqual(connection.execute(
                        "SELECT state FROM immutable_snapshots WHERE snapshot_id = ?", (snapshot_id,),
                    ).fetchone()["state"], "expired")

    def test_source_view_cancellation_releases_owned_staging(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        cancelled = threading.Event()
        write = self.snapshots._write_all

        def cancel_after_write(descriptor, data):
            write(descriptor, data)
            cancelled.set()

        with mock.patch.object(self.snapshots, "_write_all", side_effect=cancel_after_write):
            with self.assertRaises(InterruptedError):
                self.snapshots.open_source(
                    str(self.project.project_id), snapshot_id, cancellation=cancelled,
                )
        self.assertFalse(view.exists())
        self.assertEqual(list(self.snapshots.views.glob(f".{snapshot_id}.*.tmp")), [])
        with self.database.connect() as connection:
            self.assertIsNone(connection.execute(
                "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone())

    def test_source_adapter_rejects_symlinked_source_view(self) -> None:
        now = int(time.time())
        data = b"def safe():\n    return True\n"
        entry = [{
            "path": "src/safe.py", "file_type": "regular", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            entry, now=now,
        )
        self.snapshots.accept_chunk(
            self.principal, upload["upload_id"], 0, 0, data, now=now + 1,
        )
        snapshot = self.snapshots.commit(self.principal, upload["upload_id"], now=now + 2)
        adapter = self.snapshots.open_source(
            str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 3,
        )
        source_directory = adapter.root / "src"
        adapter.root.chmod(0o700)
        source_directory.chmod(0o700)
        source_directory.rename(adapter.root / "src-original")
        source_directory.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(DistributedError) as unsafe:
            self.snapshots.open_source(
                str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 4,
            )
        self.assertEqual(unsafe.exception.code, "snapshot_integrity_error")
        for name, operation in (
            ("query", lambda: adapter.query("find_symbol", {"name": "safe"})),
            ("context", lambda: adapter.build_context("Explain safe")),
        ):
            with self.subTest(operation=name):
                with self.assertRaises(DistributedError) as changed:
                    operation()
                self.assertEqual(changed.exception.code, "snapshot_integrity_error")

    def test_snapshot_index_ignores_unmanifested_view_files(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        (adapter.root / "src").chmod(0o700)
        (adapter.root / "src" / "extra.py").write_text(
            "def injected():\n    return True\n", encoding="utf-8",
        )
        self.assertEqual(adapter.query("find_symbol", {"name": "injected"})["results"], [])
        self.assertEqual(adapter.index.query("find_symbol", {"name": "injected"})["results"], [])
        self.assertIsNone(adapter.index.read_file_bytes("src/extra.py"))
        context = adapter.build_context("Explain injected in src/extra.py")
        self.assertFalse(any(item.path == "src/extra.py" for item in context.items))

    def test_snapshot_index_uses_verified_bytes_if_view_changes_after_check(self) -> None:
        source = b"def safe():\n    return 'manifest-specific'\n"
        for mutation in ("remove", "replace"):
            for operation in ("query", "context"):
                with self.subTest(mutation=mutation, operation=operation):
                    adapter = self.open_test_snapshot(source)
                    source_path = adapter.root / "src" / "safe.py"
                    source_path.parent.chmod(0o700)
                    verify = adapter.verify_indexed_sources

                    def change_after_verification():
                        result = verify()
                        source_path.unlink()
                        if mutation == "replace":
                            source_path.write_text("def injected():\n    return True\n", encoding="utf-8")
                        return result

                    with mock.patch.object(adapter, "verify_indexed_sources", side_effect=change_after_verification):
                        if operation == "query":
                            result = adapter.query("find_symbol", {"name": "safe"})
                            self.assertTrue(result["index"]["scan_complete"])
                            self.assertEqual({item["path"] for item in result["results"]}, {"src/safe.py"})
                            self.assertTrue(any(item["kind"] == "function" for item in result["results"]))
                        else:
                            context = adapter.build_context("Explain safe in src/safe.py")
                            self.assertTrue(any(
                                item.path == "src/safe.py" and "manifest-specific" in item.content
                                for item in context.items
                            ))
                    self.assertEqual(adapter.index.query("find_symbol", {"name": "injected"})["results"], [])
                    with self.assertRaises(DistributedError) as changed:
                        adapter.verify_indexed_sources()
                    self.assertEqual(changed.exception.code, "snapshot_integrity_error")

    def test_snapshot_index_rejects_replaced_view_with_matching_bytes(self) -> None:
        source = b"def safe():\n    return True\n"
        adapter = self.open_test_snapshot(source)
        self.replace_test_source_view(adapter, source)
        for operation in (
            lambda: adapter.query("find_symbol", {"name": "safe"}),
            lambda: adapter.index.query("find_symbol", {"name": "safe"}),
            lambda: adapter.index.read_source("src/safe.py"),
            lambda: adapter.index.read_file_bytes("src/safe.py"),
        ):
            with self.assertRaises(DistributedError) as changed:
                operation()
            self.assertEqual(changed.exception.code, "snapshot_integrity_error")

    def test_snapshot_open_rejects_view_replaced_after_verification(self) -> None:
        source = b"def safe():\n    return True\n"
        adapter = self.open_test_snapshot(source)
        verify_view = self.snapshots._verify_source_view

        def verify_then_replace(view, manifest, cancellation=None):
            result = verify_view(view, manifest, cancellation)
            self.replace_test_source_view(adapter, source)
            return result

        with mock.patch.object(self.snapshots, "_verify_source_view", side_effect=verify_then_replace):
            with self.assertRaises(DistributedError) as changed:
                self.snapshots.open_source(
                    str(self.project.project_id), str(adapter.status["snapshot_id"]),
                )
        self.assertEqual(changed.exception.code, "snapshot_integrity_error")

    def test_snapshot_read_rejects_replaced_intermediate_directory(self) -> None:
        for replacement in ("symlink", "hardlink", "ancestor"):
            with self.subTest(replacement=replacement):
                path = "src/nested/safe.py" if replacement == "ancestor" else "src/safe.py"
                adapter = self.open_test_snapshot(b"def safe():\n    return True\n", path=path)
                adapter.root.chmod(0o700)
                source_directory = adapter.root / "src"
                moved_directory = adapter.root / "src-original"
                real_stat = os.stat
                leaf_checks = 0

                def stat_then_replace(name, *args, **kwargs):
                    nonlocal leaf_checks
                    result = real_stat(name, *args, **kwargs)
                    if name == "safe.py" and kwargs.get("dir_fd") is not None:
                        leaf_checks += 1
                        if leaf_checks == 2:
                            source_directory.rename(moved_directory)
                            if replacement == "symlink":
                                source_directory.symlink_to(moved_directory, target_is_directory=True)
                            else:
                                source_directory.mkdir(mode=0o700)
                                if replacement == "hardlink":
                                    os.link(moved_directory / "safe.py", source_directory / "safe.py")
                                else:
                                    moved_directory.chmod(0o700)
                                    (moved_directory / "nested").rename(source_directory / "nested")
                    return result

                with mock.patch("synai.intelligence.index.os.stat", side_effect=stat_then_replace):
                    with self.assertRaises(DistributedError) as changed:
                        adapter.index.read_file_bytes(path)
                self.assertEqual(changed.exception.code, "snapshot_integrity_error")
                self.assertGreaterEqual(leaf_checks, 2)

    def test_missing_committed_snapshot_object_has_structured_error(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        object_path = self.snapshots.snapshots / str(adapter.status["snapshot_id"]) / "objects" / "0000"
        object_path.parent.chmod(0o700)
        object_path.unlink()
        with self.assertRaises(DistributedError) as missing:
            self.snapshots.open_source(
                str(self.project.project_id), str(adapter.status["snapshot_id"]),
            )
        self.assertEqual(missing.exception.code, "snapshot_integrity_error")
        self.assertEqual(missing.exception.status_code, 410)

    def test_snapshot_index_refuses_reads_after_expiry(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        contract = self.registry.create_disabled_task_contract(
            str(self.project.project_id), str(adapter.status["snapshot_id"]),
            ("repository-index",),
        )
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE distributed_tasks SET state = 'claimed', execution_target = ?, "
                "execution_claim = ?, fencing_generation = 4 WHERE task_id = ?",
                ("test-target", "test-claim", str(contract.task_id)),
            )
        with mock.patch("synai.web.snapshots.time.time", return_value=int(adapter.status["expires_at"]) + 1):
            self.assertTrue(adapter.index.query("find_symbol", {"name": "safe"})["results"])
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE distributed_tasks SET state = 'completed' WHERE task_id = ?",
                    (str(contract.task_id),),
                )
            for operation in (
                lambda: adapter.index.query("find_symbol", {"name": "safe"}),
                lambda: adapter.index.read_source("src/safe.py"),
                lambda: adapter.index.read_file_bytes("src/safe.py"),
            ):
                with self.assertRaises(DistributedError) as expired:
                    operation()
                self.assertEqual(expired.exception.code, "snapshot_expired")
        adapter.close()
        adapter.close()
        with self.assertRaises(DistributedError) as closed:
            adapter.index.query("find_symbol", {"name": "safe"})
        self.assertEqual(closed.exception.code, "snapshot_integrity_error")

    def test_retained_expired_snapshot_counts_toward_storage_limit(self) -> None:
        now = int(time.time())
        adapter = self.open_test_snapshot(b"pass")
        contract = self.registry.create_disabled_task_contract(
            str(self.project.project_id), str(adapter.status["snapshot_id"]),
            ("repository-index",),
        )
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, str(adapter.status["snapshot_id"])),
            )
            connection.execute(
                "UPDATE distributed_tasks SET state = 'claimed', execution_target = ?, "
                "execution_claim = ?, fencing_generation = 4 WHERE task_id = ?",
                ("test-target", "test-claim", str(contract.task_id)),
            )
        self.snapshots.limits = replace(self.snapshots.limits, max_storage_bytes=8)

        def metadata(path: str, data: bytes):
            return [{
                "path": path, "file_type": "regular", "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }]

        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            metadata("first.py", b"pass"), now=now,
        )
        with self.assertRaises(DistributedError) as full:
            self.snapshots.begin(
                self.principal, str(self.project.project_id), str(self.binding.binding_id),
                metadata("second.py", b"x"), now=now,
            )
        self.assertEqual(full.exception.code, "snapshot_storage_full")
        self.snapshots.accept_chunk(
            self.principal, str(upload["upload_id"]), 0, 0, b"pass", now=now,
        )
        with self.assertRaises(DistributedError) as commit_full:
            self.snapshots.commit(self.principal, str(upload["upload_id"]), now=now)
        self.assertEqual(commit_full.exception.code, "snapshot_storage_full")
        self.assertEqual(
            self.snapshots.upload_status(self.principal, str(upload["upload_id"]), now=now)["state"],
            "receiving",
        )
        self.snapshots.limits = replace(self.snapshots.limits, max_storage_bytes=12)
        committed = self.snapshots.commit(
            self.principal, str(upload["upload_id"]), now=now,
        )
        self.assertEqual(committed["state"], "available")
        self.assertEqual(adapter.index.read_source("src/safe.py").text, "pass")

    def test_snapshot_index_query_results_cannot_mutate_captured_symbols(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        result = adapter.index.query("find_symbol", {"name": "safe"})
        symbol = next(item for item in result["results"] if item["kind"] == "function")
        symbol["name"] = "injected"
        symbol["qualified_name"] = "src.safe.injected"
        self.assertEqual(adapter.index.query("find_symbol", {"name": "injected"})["results"], [])
        self.assertTrue(any(
            item["kind"] == "function"
            for item in adapter.index.query("find_symbol", {"name": "safe"})["results"]
        ))

    def test_snapshot_index_includes_approved_environment_templates(self) -> None:
        source = b"EXAMPLE_VALUE=public-placeholder\n"
        for path in (".env.example", ".env.sample", ".env.template"):
            with self.subTest(path=path):
                adapter = self.open_test_snapshot(source, path)
                result = adapter.query("search_code", {"query": "public-placeholder"})
                self.assertTrue(result["index"]["scan_complete"])
                self.assertEqual([item["path"] for item in result["results"]], [path])

    def test_snapshot_syntax_budget_and_capture_cancellation(self) -> None:
        source = b"x\n" * 5
        with mock.patch("synai.web.snapshots._MAX_SNAPSHOT_SYNTAX_TOKENS", 10, create=True):
            limited = self.open_test_snapshot(source)
        result = limited.index.query("get_project_structure", {})
        self.assertFalse(result["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_tokens", result["truncation_reasons"])
        self.assertEqual(limited.index.read_source("src/safe.py").text, source.decode())

        with mock.patch("synai.web.snapshots._MAX_SNAPSHOT_SYNTAX_TOKENS", 11, create=True):
            exact = self.open_test_snapshot(source)
        result = exact.index.query("find_references", {"name": "x"})
        self.assertTrue(result["index"]["scan_complete"])
        self.assertEqual(len(result["results"]), 5)

        cancelled = threading.Event()
        generate_tokens = tokenize.generate_tokens

        def cancel_during_tokenization(readline):
            for token in generate_tokens(readline):
                cancelled.set()
                yield token

        with mock.patch("synai.web.snapshots.tokenize.generate_tokens", side_effect=cancel_during_tokenization):
            with self.assertRaises(InterruptedError):
                self.snapshots.open_source(
                    str(self.project.project_id), str(exact.status["snapshot_id"]),
                    cancellation=cancelled,
                )

    def test_snapshot_syntax_budget_bounds_dense_python(self) -> None:
        source = b"x\n" * 100_000
        adapter = self.open_test_snapshot(source)
        response = adapter.index.query("find_references", {"name": "x"})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_tokens", response["truncation_reasons"])
        self.assertEqual(response["results"], [])
        self.assertEqual(adapter.index.read_source("src/safe.py").text, source.decode())

    def test_snapshot_syntax_identifier_limit_prevents_scope_amplification(self) -> None:
        identifier = "a" * 512
        exact = self.open_test_snapshot(f"def {identifier}():\n    x\n".encode())
        self.assertTrue(exact.index.query("find_symbol", {"name": identifier})["results"])
        source = f"def {identifier}a():\n".encode() + b"    x\n" * 1_000
        limited = self.open_test_snapshot(source)
        response = limited.index.query("find_references", {"name": "x"})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_identifier_length", response["truncation_reasons"])
        self.assertEqual(response["results"], [])
        self.assertEqual(limited.index.read_source("src/safe.py").text, source.decode())

    def test_snapshot_syntax_record_budget_limits_amplified_scopes(self) -> None:
        source = f"def {'a' * 512}():\n".encode() + b"    x\n" * 18_000
        adapter = self.open_test_snapshot(source)
        response = adapter.index.query("find_references", {"name": "x"})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_records", response["truncation_reasons"])
        self.assertEqual(response["results"], [])
        self.assertEqual(adapter.index.read_source("src/safe.py").text, source.decode())

    def test_snapshot_syntax_record_character_budget_exact_boundary(self) -> None:
        prefix = f"def {'a' * 395}():\n".encode() + b"    x\n" * 19_922
        exact = self.open_test_snapshot(prefix + b"    " + b"x" * 90 + b"\n")
        self.assertTrue(exact.index.query("get_project_structure", {})["index"]["scan_complete"])
        exceeded = self.open_test_snapshot(prefix + b"    " + b"x" * 91 + b"\n")
        response = exceeded.index.query("get_project_structure", {})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_records", response["truncation_reasons"])

    def test_snapshot_syntax_record_budget_is_shared_across_files(self) -> None:
        exact = self.open_test_snapshot(b"x\n" * 19_999)
        self.assertTrue(exact.index.query("get_project_structure", {})["index"]["scan_complete"])
        now = int(time.time())
        content = b"x\n" * 10_000
        manifest = [
            {"path": path, "file_type": "regular", "size_bytes": len(content),
             "sha256": hashlib.sha256(content).hexdigest()}
            for path in ("src/a.py", "src/b.py")
        ]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            manifest, now=now,
        )
        for index in range(len(manifest)):
            self.snapshots.accept_chunk(self.principal, upload["upload_id"], index, 0, content, now=now + 1)
        snapshot = self.snapshots.commit(self.principal, upload["upload_id"], now=now + 2)
        adapter = self.snapshots.open_source(
            str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 3,
        )
        response = adapter.index.query("get_project_structure", {})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_records", response["truncation_reasons"])
        self.assertEqual(response["index"]["indexed_files"], 2)

    def test_snapshot_uppercase_python_is_parsed_and_budgeted(self) -> None:
        adapter = self.open_test_snapshot(b"def upper():\n    return True\n", path="src/upper.PY")
        self.assertTrue(adapter.index.query("find_symbol", {"name": "upper"})["results"])
        with mock.patch("synai.web.snapshots._MAX_SNAPSHOT_SYNTAX_TOKENS", 10):
            dense = self.open_test_snapshot(b"x\n" * 5, path="src/dense.PY")
        response = dense.index.query("find_references", {"name": "x"})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_snapshot_syntax_tokens", response["truncation_reasons"])

    def test_snapshot_capture_reports_deadline_exceeded_during_parse(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        clock = {"value": 0.0}
        parse_file = RepositoryIndex._parse_file

        def finish_after_deadline(index, *args, **kwargs):
            item = parse_file(index, *args, **kwargs)
            clock["value"] = 2.0
            return item

        with (
            mock.patch("synai.intelligence.index.IndexLimits", return_value=IndexLimits(max_scan_seconds=1)),
            mock.patch("synai.web.snapshots.time.monotonic", side_effect=lambda: clock["value"]),
            mock.patch.object(_SnapshotRepositoryIndex, "_parse_file", new=finish_after_deadline),
        ):
            index = _SnapshotRepositoryIndex(
                adapter.root, adapter.manifest, self.snapshots.limits.max_file_bytes,
                adapter.root.lstat(), adapter.index._check_available,
            )
        response = index.query("get_project_structure", {})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertIn("maximum_scan_duration", response["truncation_reasons"])

    def test_snapshot_index_obeys_byte_limit_and_cancellation(self) -> None:
        source = b"def safe():\n    return True\n"
        adapter = self.open_test_snapshot(source)
        with mock.patch(
            "synai.intelligence.index.IndexLimits",
            return_value=IndexLimits(max_total_bytes=len(source) - 1),
        ):
            limited = _SnapshotRepositoryIndex(
                adapter.root, adapter.manifest, self.snapshots.limits.max_file_bytes,
                adapter.root.lstat(), adapter.index._check_available,
            )
        response = limited.query("get_project_structure", {})
        self.assertTrue(response["truncated"])
        self.assertFalse(response["index"]["scan_complete"])
        self.assertEqual(response["index"]["indexed_bytes"], 0)
        self.assertIn("maximum_total_indexed_bytes", response["truncation_reasons"])

        with mock.patch(
            "synai.intelligence.index.IndexLimits",
            return_value=IndexLimits(max_total_bytes=len(source)),
        ):
            exact = _SnapshotRepositoryIndex(
                adapter.root, adapter.manifest, self.snapshots.limits.max_file_bytes,
                adapter.root.lstat(), adapter.index._check_available,
            )
        response = exact.query("get_project_structure", {})
        self.assertFalse(response["truncated"])
        self.assertTrue(response["index"]["scan_complete"])
        self.assertEqual(response["index"]["indexed_bytes"], len(source))

        with mock.patch(
            "synai.intelligence.index.IndexLimits", return_value=IndexLimits(max_files=1),
        ):
            limited_paths = _SnapshotRepositoryIndex(
                adapter.root, adapter.manifest, self.snapshots.limits.max_file_bytes,
                adapter.root.lstat(), adapter.index._check_available,
            )
        response = limited_paths.query("get_project_structure", {})
        self.assertFalse(response["index"]["scan_complete"])
        self.assertEqual(response["index"]["indexed_files"], 0)
        self.assertIn("maximum_indexed_paths", response["truncation_reasons"])

        with mock.patch(
            "synai.intelligence.index.IndexLimits", return_value=IndexLimits(max_files=2),
        ):
            exact_paths = _SnapshotRepositoryIndex(
                adapter.root, adapter.manifest, self.snapshots.limits.max_file_bytes,
                adapter.root.lstat(), adapter.index._check_available,
            )
        response = exact_paths.query("get_project_structure", {})
        self.assertTrue(response["index"]["scan_complete"])
        self.assertEqual(response["index"]["indexed_files"], 1)

        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            exact.query("find_symbol", {"name": "safe"}, cancelled)

    def test_snapshot_object_fifo_is_rejected_without_blocking(self) -> None:
        adapter = self.open_test_snapshot(b"def safe():\n    return True\n")
        object_path = self.snapshots.snapshots / str(adapter.status["snapshot_id"]) / "objects" / "0000"
        object_path.parent.chmod(0o700)
        object_path.unlink()
        os.mkfifo(object_path)
        opening = threading.Event()
        finished = threading.Event()
        outcome: dict[str, object] = {}
        read_private_file = self.snapshots._read_private_file

        def signal_open(path: Path, maximum: int) -> bytes:
            if path == object_path:
                opening.set()
            return read_private_file(path, maximum)

        def reopen() -> None:
            try:
                self.snapshots.open_source(
                    str(self.project.project_id), str(adapter.status["snapshot_id"]),
                )
            except Exception as exc:
                outcome["error"] = exc
            finally:
                finished.set()

        with mock.patch.object(self.snapshots, "_read_private_file", side_effect=signal_open):
            worker = threading.Thread(target=reopen, daemon=True)
            worker.start()
            self.assertTrue(opening.wait(5), "Snapshot FIFO open did not start")
            completed_without_writer = finished.wait(3)
            if not completed_without_writer:
                descriptor = os.open(object_path, os.O_RDWR | os.O_NONBLOCK)
                os.close(descriptor)
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertTrue(completed_without_writer, "Opening a snapshot FIFO blocked")
        self.assertIsInstance(outcome.get("error"), DistributedError)

    def test_open_source_adapter_rejects_removed_manifest_file(self) -> None:
        now = int(time.time())
        data = b"def safe():\n    return True\n"
        entry = [{
            "path": "src/safe.py", "file_type": "regular", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        upload = self.snapshots.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            entry, now=now,
        )
        self.snapshots.accept_chunk(self.principal, upload["upload_id"], 0, 0, data, now=now + 1)
        snapshot = self.snapshots.commit(self.principal, upload["upload_id"], now=now + 2)
        adapter = self.snapshots.open_source(
            str(self.project.project_id), str(snapshot["snapshot_id"]), now=now + 3,
        )
        (adapter.root / "src").chmod(0o700)
        (adapter.root / "src" / "safe.py").unlink()
        for name, operation in (
            ("query", lambda: adapter.query("find_symbol", {"name": "safe"})),
            ("context", lambda: adapter.build_context("Explain safe")),
        ):
            with self.subTest(operation=name):
                with self.assertRaises(DistributedError) as changed:
                    operation()
                self.assertEqual(changed.exception.code, "snapshot_integrity_error")

    def test_interrupted_upload_restart_concurrent_commit_and_referenced_retention(self) -> None:
        now = int(time.time())
        limits = SnapshotLimits(
            max_files=4,
            max_file_bytes=64,
            max_total_bytes=128,
            max_path_depth=4,
            max_path_length=128,
            max_chunk_bytes=4,
            max_concurrent_uploads_per_device=1,
            max_temporary_bytes=1024,
            max_storage_bytes=1024,
            upload_deadline_seconds=30,
            retention_seconds=300,
        )
        store = SnapshotStore(self.database, self.registry, limits)
        store.initialize()
        content = b"ten-bytes"
        entry = [{
            "path": "readme.txt", "file_type": "regular", "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }]
        upload = store.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            entry, idempotency_key="interrupted-upload-key-01", now=now,
        )
        upload_id = str(upload["upload_id"])
        store.accept_chunk(self.principal, upload_id, 0, 0, content[:4], now=now + 1)
        restarted = SnapshotStore(self.database, self.registry, limits)
        restarted.initialize()
        restarted.accept_chunk(self.principal, upload_id, 0, 1, content[4:8], now=now + 2)
        restarted.accept_chunk(self.principal, upload_id, 0, 2, content[8:], now=now + 3)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(
                lambda _: restarted.commit(self.principal, upload_id, now=now + 4),
                range(2),
            ))
        self.assertEqual(results[0]["snapshot_id"], results[1]["snapshot_id"])
        snapshot_id = results[0]["snapshot_id"]
        contract = self.registry.create_disabled_task_contract(
            str(self.project.project_id), snapshot_id, ("repository-index",), now=now + 5,
        )
        self.assertEqual(contract.state, "not_enabled")
        self.assertEqual(contract.lease_generation, 0)
        self.assertIsNone(contract.selected_execution_target)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now + 10, snapshot_id),
            )
            connection.execute(
                "UPDATE distributed_tasks SET state = 'claimed', execution_target = ?, "
                "execution_claim = ?, fencing_generation = 4 WHERE task_id = ?",
                ("test-target", "test-claim", str(contract.task_id)),
            )
        restarted.cleanup(now + 11)
        self.assertEqual(
            restarted.snapshot_status(str(self.project.project_id), snapshot_id, now=now + 11)["state"],
            "available",
        )
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE distributed_tasks SET state = 'completed' WHERE task_id = ?",
                (str(contract.task_id),),
            )
        restarted.cleanup(now + 12)
        with self.assertRaises(DistributedError) as expired:
            restarted.snapshot_status(str(self.project.project_id), snapshot_id, now=now + 12)
        self.assertEqual(expired.exception.code, "snapshot_expired")

        abandoned = restarted.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            [{
                "path": "unfinished.txt", "file_type": "regular", "size_bytes": 9,
                "sha256": hashlib.sha256(b"abandoned").hexdigest(),
            }],
            idempotency_key="abandoned-upload-key-0001", now=now + 20,
        )
        unfinished_path = restarted.uploads / abandoned["upload_id"]
        self.assertTrue(unfinished_path.exists())
        restarted.cleanup(now + 51)
        self.assertFalse(unfinished_path.exists())
        with self.assertRaises(DistributedError) as upload_expired:
            restarted.upload_status(self.principal, abandoned["upload_id"], now=now + 51)
        self.assertEqual(upload_expired.exception.code, "upload_expired")

    def test_concurrent_upload_admission_waits_for_staged_ownership(self) -> None:
        now = int(time.time())
        manifest = [{
            "path": "readme.txt", "file_type": "regular", "size_bytes": 4,
            "sha256": hashlib.sha256(b"test").hexdigest(),
        }]
        context = multiprocessing.get_context("spawn")
        started, finished = context.Event(), context.Event()
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(
            target=_begin_upload_in_process,
            args=(
                str(self.database.storage.root), self.principal, str(self.project.project_id),
                str(self.binding.binding_id), manifest, now, started, finished, sender,
            ),
        )
        staged, release = threading.Event(), threading.Event()
        fsync_directory = self.snapshots._fsync_directory

        def pause_after_staging(path):
            fsync_directory(path)
            if path == self.snapshots.uploads:
                staged.set()
                if not release.wait(5):
                    raise TimeoutError("Snapshot upload staging was not released")

        with ThreadPoolExecutor(max_workers=1) as executor:
            try:
                with mock.patch.object(
                    self.snapshots, "_fsync_directory", side_effect=pause_after_staging,
                ):
                    first = executor.submit(
                        self.snapshots.begin, self.principal, str(self.project.project_id),
                        str(self.binding.binding_id), manifest, "concurrent-upload-key-01", now,
                    )
                    self.assertTrue(staged.wait(5))
                    process.start()
                    sender.close()
                    self.assertTrue(started.wait(5))
                    self.assertFalse(finished.wait(1))
                    release.set()
                    first_upload = first.result(timeout=5)
                self.assertTrue(receiver.poll(5))
                second_upload = receiver.recv()
                self.assertEqual(second_upload[0], "ok", second_upload)
                self.assertNotEqual(first_upload["upload_id"], second_upload[1])
                process.join(5)
                self.assertEqual(process.exitcode, 0)
            finally:
                release.set()
                if process.is_alive():
                    process.terminate()
                    process.join(5)
                receiver.close()

    def test_snapshot_listing_isolates_expired_records_and_retains_task_sources(self) -> None:
        now = int(time.time())
        snapshot_ids: list[str] = []
        for index, content in enumerate((b"expired", b"retained", b"available")):
            manifest = [{
                "path": f"source-{index}.txt",
                "file_type": "regular",
                "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }]
            upload = self.snapshots.begin(
                self.principal,
                str(self.project.project_id),
                str(self.binding.binding_id),
                manifest,
                idempotency_key=f"mixed-snapshot-listing-{index:02d}",
                now=now,
            )
            self.snapshots.accept_chunk(
                self.principal, str(upload["upload_id"]), 0, 0, content, now=now + 1,
            )
            snapshot = self.snapshots.commit(
                self.principal, str(upload["upload_id"]), now=now + 2,
            )
            snapshot_ids.append(str(snapshot["snapshot_id"]))

        retained_task = self.registry.create_disabled_task_contract(
            str(self.project.project_id), snapshot_ids[1], (), now=now + 2,
        )
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id IN (?, ?)",
                (now + 1, snapshot_ids[0], snapshot_ids[1]),
            )
            connection.execute(
                "UPDATE distributed_tasks SET state = 'queued' WHERE task_id = ?",
                (str(retained_task.task_id),),
            )

        listed = self.snapshots.list_snapshots(str(self.project.project_id), now=now + 4)
        listed_ids = [str(snapshot["snapshot_id"]) for snapshot in listed]
        self.assertEqual(listed_ids, sorted([snapshot_ids[1], snapshot_ids[2]], reverse=True))
        with self.assertRaises(DistributedError) as expired:
            self.snapshots.snapshot_status(
                str(self.project.project_id), snapshot_ids[0], now=now + 4,
            )
        self.assertEqual(expired.exception.code, "snapshot_expired")

    def test_memory_preview_is_read_only_and_does_not_touch_legacy_projects(self) -> None:
        with self.database.connect() as connection:
            before = connection.execute("SELECT count(*) FROM memory_associations").fetchone()[0]
            legacy_count = connection.execute("SELECT count(*) FROM projects").fetchone()[0]
        preview = self.registry.authorize_memory_association_preview(
            hashlib.sha256(b"legacy").hexdigest(),
            str(self.project.project_id),
            {"source": "operator_preview", "source_version": 1},
            now=1010,
        )
        self.assertFalse(preview["migration_enabled"])
        self.assertIsNone(preview["record_count"])
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM memory_associations").fetchone()[0], before)
            self.assertEqual(connection.execute("SELECT count(*) FROM projects").fetchone()[0], legacy_count)

    def test_schema_three_preserves_existing_v2_web_records(self) -> None:
        legacy_database = MetadataDatabase(self.root / "legacy-data")
        path = legacy_database.path
        legacy_database.storage.initialize()
        legacy_database._private_directory(legacy_database.directory)
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            CREATE TABLE credentials(singleton INTEGER PRIMARY KEY, password_hash TEXT NOT NULL);
            CREATE TABLE sessions(token_hash TEXT PRIMARY KEY, csrf_hash TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL);
            CREATE TABLE login_limits(peer_hash TEXT PRIMARY KEY, window_start INTEGER NOT NULL, attempts INTEGER NOT NULL, blocked_until INTEGER NOT NULL);
            CREATE TABLE projects(project_id TEXT PRIMARY KEY, workspace_key TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, device_id INTEGER NOT NULL, inode INTEGER NOT NULL, owner_uid INTEGER NOT NULL, registered_at INTEGER NOT NULL);
            CREATE TABLE workspace_lease_generations(workspace_key TEXT NOT NULL, generation INTEGER NOT NULL, owner_id TEXT NOT NULL, workflow_id TEXT NOT NULL, task_id TEXT NOT NULL, label TEXT NOT NULL, token_hash TEXT NOT NULL, acquired_at INTEGER NOT NULL, released_at INTEGER, status TEXT NOT NULL, PRIMARY KEY(workspace_key, generation));
            INSERT INTO projects VALUES ('legacy-project', 'old', 'Old', 1, 2, 3, 4);
            INSERT INTO sessions VALUES ('session-hash', 'csrf-hash', 5, 6);
            PRAGMA user_version = 2;
            """
        )
        connection.close()
        os.chmod(path, 0o600)
        legacy_database.initialize()
        with legacy_database.connect() as migrated:
            self.assertEqual(
                migrated.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )
            self.assertIn(
                "project_activity_events",
                {
                    row["name"] for row in migrated.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'",
                    ).fetchall()
                },
            )
            self.assertEqual(migrated.execute("SELECT project_id FROM projects").fetchone()[0], "legacy-project")
            self.assertEqual(migrated.execute("SELECT token_hash FROM sessions").fetchone()[0], "session-hash")
            self.assertEqual(migrated.execute("SELECT count(*) FROM logical_projects").fetchone()[0], 0)

    def test_v12_database_gains_reconciliation_tables_without_touching_tasks(self) -> None:
        reconciliation = {
            "broker_claim_acknowledgements", "production_reconciliation_requests", "production_reconciliation_evidence",
            "production_reconciliation_decisions", "production_reconciliation_audit",
        }
        with self.database.connect() as connection:
            for table in (
                "broker_claim_acknowledgements", "production_reconciliation_audit",
                "production_reconciliation_decisions", "production_reconciliation_evidence",
                "production_reconciliation_requests",
            ):
                connection.execute(f"DROP TABLE {table}")
            connection.execute("ALTER TABLE production_tasks DROP COLUMN image_profile_id")
            connection.execute("PRAGMA user_version = 12")
        self.database.initialize()
        with self.database.connect() as connection:
            tables = {
                row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], MetadataDatabase.SCHEMA_VERSION)
        self.assertLessEqual(reconciliation | {"production_tasks", "production_execution_slot"}, tables)

    def test_v14_database_gains_reconciliation_history_indexes(self) -> None:
        with self.database.connect() as connection:
            connection.execute("DROP INDEX production_reconciliation_decisions_task")
            connection.execute("DROP INDEX production_reconciliation_evidence_task")
            connection.execute("PRAGMA user_version = 14")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], MetadataDatabase.SCHEMA_VERSION)
            plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT evidence_id FROM production_reconciliation_decisions "
                "WHERE task_id = ? ORDER BY decided_at DESC, rowid DESC LIMIT 51",
                ("a" * 32,),
            ).fetchall()
            evidence_plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT e.*, r.lease_generation FROM production_reconciliation_evidence e "
                "JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
                "WHERE r.task_id = ? AND r.lease_generation >= ? AND e.task_id = r.task_id "
                "ORDER BY r.lease_generation DESC LIMIT 50",
                ("a" * 32, 0),
            ).fetchall()
            history_plan = connection.execute(
                "EXPLAIN QUERY PLAN SELECT evidence_json FROM production_reconciliation_evidence WHERE task_id = ?",
                ("a" * 32,),
            ).fetchall()
        self.assertTrue(any("production_reconciliation_decisions_task" in row["detail"] for row in plan))
        self.assertFalse(any("USE TEMP B-TREE" in row["detail"] for row in evidence_plan), evidence_plan)
        self.assertTrue(any(
            "SEARCH r" in row["detail"] and "task_id=?" in row["detail"] and "lease_generation>?" in row["detail"]
            for row in evidence_plan
        ), evidence_plan)
        self.assertTrue(any(
            "SEARCH e" in row["detail"] and "request_id=?" in row["detail"]
            for row in evidence_plan
        ), evidence_plan)
        self.assertTrue(any("production_reconciliation_evidence_task" in row["detail"] for row in history_plan))

    def test_snapshot_staging_schema_upgrade_preserves_existing_snapshots(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        with self.database.connect() as connection:
            connection.execute("DROP TABLE snapshot_storage_entries")
            connection.execute("DROP TABLE snapshot_view_entries")
            connection.execute("DROP TABLE snapshot_view_staging")
            connection.execute("DROP TABLE snapshot_views")
            _drop_v10_schema(connection)
            connection.execute("PRAGMA user_version = 6")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )
            self.assertEqual(connection.execute(
                "SELECT snapshot_id FROM immutable_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()["snapshot_id"], snapshot_id)
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as restored:
            self.assertEqual(restored.index.read_source("src/safe.py").text, "pass")
            legacy_view = restored.root
        now = int(time.time())
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                (now - 1, snapshot_id),
            )
        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            self.snapshots.expire(now)
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual((legacy_view / "src" / "safe.py").read_bytes(), b"pass")

    def test_snapshot_entry_schema_upgrade_preserves_v7_view_records(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        view = adapter.root
        adapter.close()
        with self.database.connect() as connection:
            before = tuple(connection.execute(
                "SELECT manifest_digest, device, inode FROM snapshot_views WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone())
            connection.execute("DROP TABLE snapshot_storage_entries")
            connection.execute("DROP TABLE snapshot_view_entries")
            _drop_v10_schema(connection)
            connection.execute("PRAGMA user_version = 7")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )
            self.assertEqual(tuple(connection.execute(
                "SELECT manifest_digest, device, inode FROM snapshot_views WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()), before)
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM snapshot_view_entries",
            ).fetchone()[0], 0)
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as restored:
            self.assertEqual(restored.index.read_source("src/safe.py").text, "pass")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE immutable_snapshots SET expires_at = 0 WHERE snapshot_id = ?",
                (snapshot_id,),
            )
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.expire()
        self.assertEqual((view / "src" / "safe.py").read_bytes(), b"pass")

    def test_snapshot_storage_schema_upgrade_preserves_v8_entries(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        adapter.close()
        with self.database.connect() as connection:
            before = [tuple(row) for row in connection.execute(
                "SELECT path, kind, device, inode FROM snapshot_view_entries WHERE snapshot_id = ? "
                "ORDER BY path", (snapshot_id,),
            )]
            connection.execute("DROP TABLE snapshot_storage_entries")
            _drop_v10_schema(connection)
            connection.execute("PRAGMA user_version = 8")
        self.database.initialize()
        with self.database.connect() as connection:
            after = [tuple(row) for row in connection.execute(
                "SELECT path, kind, device, inode FROM snapshot_view_entries WHERE snapshot_id = ? "
                "ORDER BY path", (snapshot_id,),
            )]
            self.assertEqual(before, after)
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as restored:
            self.assertEqual(restored.index.read_source("src/safe.py").text, "pass")

    def test_v7_interrupted_staging_without_entry_records_is_preserved(self) -> None:
        adapter = self.open_test_snapshot(b"pass")
        snapshot_id = str(adapter.status["snapshot_id"])
        digest = str(adapter.status["manifest_digest"])
        view = adapter.root
        adapter.close()
        self.snapshots._remove_tree(view)
        token = "d" * 32
        staging = self.snapshots.views / f".{snapshot_id}.{token}.tmp"
        staging.mkdir(mode=0o700)
        (staging / "src").mkdir(mode=0o700)
        source = staging / "src" / "safe.py"
        source.write_bytes(b"pass")
        source.chmod(0o600)
        info = staging.lstat()
        with self.database.connect() as connection:
            connection.execute("DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,))
            connection.execute(
                "INSERT INTO snapshot_view_staging"
                "(snapshot_id, token, manifest_digest, staging_device, staging_inode) "
                "VALUES (?, ?, ?, ?, ?)",
                (snapshot_id, token, digest, str(info.st_dev), str(info.st_ino)),
            )
            connection.execute("DROP TABLE snapshot_storage_entries")
            connection.execute("DROP TABLE snapshot_view_entries")
            _drop_v10_schema(connection)
            connection.execute("PRAGMA user_version = 7")
        self.database.initialize()
        restarted = SnapshotStore(self.database, self.registry)
        with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
            restarted.initialize()
        self.assertIn("snapshot_view_recovery_required", "\n".join(logs.output))
        self.assertEqual(source.read_bytes(), b"pass")
        with self.database.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
            ).fetchone()["token"], token)
        with self.assertRaises(DistributedError) as conflict:
            restarted.open_source(str(self.project.project_id), snapshot_id)
        self.assertEqual(conflict.exception.code, "snapshot_view_recovery_required")


class DistributedApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(
            WebConfig(Path(self.temp.name) / "data", (), initial_password=PASSWORD),
            provider=_Provider(),
        )
        self.context = TestClient(self.app)
        self.client = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        login = self.client.post(
            "/api/v1/auth/login", json={"password": PASSWORD}, headers={"Origin": ORIGIN},
        )
        self.assertEqual(login.status_code, 200)
        self.csrf = login.json()["csrf_token"]
        self.operator_headers = {"Origin": ORIGIN, "X-CSRF-Token": self.csrf}

    def _enroll(self) -> tuple[str, str, Ed25519PrivateKey]:
        challenge = self.client.post(
            "/api/v1/devices/pairing-challenges", headers=self.operator_headers,
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        data = challenge.json()
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        signature = key.sign(enrollment_message(
            data["challenge_id"], data["challenge_secret"], public, 1, CAPABILITIES,
        ))
        response = self.client.post(
            "/api/v1/device-enrollments",
            json={
                "challenge_id": data["challenge_id"],
                "challenge_secret": data["challenge_secret"],
                "public_key": base64.b64encode(public).decode("ascii"),
                "protocol_version": 1,
                "capabilities": CAPABILITIES,
                "signature": base64.b64encode(signature).decode("ascii"),
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        enrollment = response.json()
        authorized = self.client.post(
            f"/api/v1/devices/{enrollment['device_id']}/authorize",
            headers=self.operator_headers,
        )
        self.assertEqual(authorized.status_code, 200, authorized.text)
        return enrollment["device_id"], enrollment["credential"], key

    @staticmethod
    def _device_headers(
        device_id: str,
        credential: str,
        key: Ed25519PrivateKey,
        method: str,
        path: str,
        body: bytes,
    ) -> dict[str, str]:
        timestamp = int(time.time())
        nonce = secrets.token_urlsafe(18)
        signature = key.sign(device_request_message(method, path, timestamp, nonce, body))
        return {
            "X-SynAI-Device-ID": device_id,
            "X-SynAI-Device-Credential": credential,
            "X-SynAI-Device-Timestamp": str(timestamp),
            "X-SynAI-Device-Nonce": nonce,
            "X-SynAI-Device-Signature": base64.b64encode(signature).decode("ascii"),
        }

    def test_authenticated_logical_project_device_binding_snapshot_flow(self) -> None:
        project_body = canonical_json({"name": "API logical project", "registration_key": "api-project-key-001"})
        project_path = "/api/v1/logical-projects"
        project_response = self.client.post(
            project_path, content=project_body,
            headers={**self.operator_headers, "Content-Type": "application/json"},
        )
        self.assertEqual(project_response.status_code, 201, project_response.text)
        project = project_response.json()
        self.assertEqual(project["schema_version"], 1)

        device_id, credential, key = self._enroll()
        binding_body = canonical_json({"device_id": device_id, "name": "Test laptop"})
        binding_path = f"/api/v1/logical-projects/{project['id']}/bindings"
        binding_response = self.client.post(
            binding_path, content=binding_body,
            headers={**self.operator_headers, "Content-Type": "application/json"},
        )
        self.assertEqual(binding_response.status_code, 201, binding_response.text)
        binding = binding_response.json()

        code = b"def immutable_source():\n    return 'snapshot'\n"
        upload_manifest = [{
            "path": "src/core.py", "file_type": "regular", "size_bytes": len(code),
            "sha256": hashlib.sha256(code).hexdigest(),
        }]
        upload_body = canonical_json({
            "project_id": project["id"], "binding_id": binding["id"],
            "idempotency_key": "api-upload-key-0000001", "files": upload_manifest,
        })
        upload_path = f"/api/v1/device/{device_id}/snapshot-uploads"
        upload = self.client.post(
            upload_path, content=upload_body,
            headers={
                **self._device_headers(device_id, credential, key, "POST", upload_path, upload_body),
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(upload.status_code, 201, upload.text)
        upload_id = upload.json()["upload_id"]
        status_path = f"/api/v1/device/{device_id}/snapshot-uploads/{upload_id}"
        status = self.client.get(
            status_path,
            headers=self._device_headers(device_id, credential, key, "GET", status_path, b""),
        )
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["state"], "receiving")
        chunk_path = (
            f"/api/v1/device/{device_id}/snapshot-uploads/{upload_id}/files/0/chunks/0"
        )
        chunk = self.client.put(
            chunk_path, content=code,
            headers=self._device_headers(device_id, credential, key, "PUT", chunk_path, code),
        )
        self.assertEqual(chunk.status_code, 200, chunk.text)
        duplicate = self.client.put(
            chunk_path, content=code,
            headers=self._device_headers(device_id, credential, key, "PUT", chunk_path, code),
        )
        self.assertTrue(duplicate.json()["duplicate"])
        commit_path = f"/api/v1/device/{device_id}/snapshot-uploads/{upload_id}/commit"
        committed = self.client.post(
            commit_path,
            headers=self._device_headers(device_id, credential, key, "POST", commit_path, b""),
        )
        self.assertEqual(committed.status_code, 200, committed.text)
        repeated_commit = self.client.post(
            commit_path,
            headers=self._device_headers(device_id, credential, key, "POST", commit_path, b""),
        )
        self.assertEqual(repeated_commit.status_code, 200, repeated_commit.text)
        self.assertEqual(repeated_commit.json()["snapshot_id"], committed.json()["snapshot_id"])
        listed = self.client.get(f"/api/v1/logical-projects/{project['id']}/snapshots")
        self.assertEqual(len(listed.json()["snapshots"]), 1)
        self.assertEqual(
            self.client.get(f"/api/v1/logical-projects/{project['id']}/tasks").json(),
            {"tasks": [], "execution_available": False},
        )
        self.assertEqual(
            self.client.get("/api/v1/execution-targets").json(),
            {
                "schema_version": 1,
                "targets": [],
                "execution_available": False,
                "broker_available": False,
            },
        )
        self.assertEqual(
            self.client.get("/api/v1/devices").json()["devices"][0]["id"], device_id,
        )
        self.assertEqual(
            self.client.get("/api/v1/projects").json()["projects"], [],
        )
        self.assertEqual(
            self.client.get("/api/v1/devices").status_code, 200,
        )
        task = self.app.state.services.distributed.create_disabled_task_contract(
            project["id"], committed.json()["snapshot_id"], ("repository-index",),
        )
        tasks = self.client.get(f"/api/v1/logical-projects/{project['id']}/tasks").json()["tasks"]
        self.assertEqual(tasks[0]["task_id"], str(task.task_id))
        self.assertEqual(tasks[0]["state"], "not_enabled")
        self.assertEqual(tasks[0]["lease_generation"], 0)
        self.assertFalse(self.client.post(
            f"/api/v1/device/{'f' * 32}/credential/rotate",
            headers=self._device_headers(
                device_id, credential, key, "POST",
                f"/api/v1/device/{'f' * 32}/credential/rotate", b"",
            ),
        ).is_success)

    def test_principal_separation_no_legacy_mutation_endpoint_or_forged_device(self) -> None:
        project = self.client.get("/api/v1/logical-projects")
        self.assertEqual(project.status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/v1/device/" + "a" * 32 + "/snapshot-uploads",
                json={"project_id": "a" * 32, "binding_id": "a" * 32, "files": []},
            ).status_code,
            401,
        )
        paths = set(self.app.openapi()["paths"])
        execution = {path for path in paths if "execute" in path}
        self.assertEqual(execution, {
            "/api/v1/logical-projects/{project_id}/production-tasks/{task_id}/execute",
            "/api/v1/logical-projects/{project_id}/production-tasks/{task_id}/execute/reserve",
        })
        self.assertFalse(any("terminal" in path or "runtime" in path for path in paths))
        self.assertNotIn("/api/v1/projects/{project_id}/files", paths)


if __name__ == "__main__":
    unittest.main()

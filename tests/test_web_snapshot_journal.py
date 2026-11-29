"""Crash recovery, ownership and storage-accounting tests for snapshot commits."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import multiprocessing
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from synai.web.database import MetadataDatabase
from synai.web.distributed import (
    DistributedError,
    DistributedRegistry,
    Enrollment,
    canonical_json,
    device_request_message,
    enrollment_message,
)
from synai.web import snapshots as snapshots_module
from synai.web.snapshots import SnapshotLimits, SnapshotStore


def _drop_v12_schema(connection) -> None:
    """Remove schema-v12 production-task and v13 reconciliation tables to simulate an older database."""
    for table in (
        "broker_claim_acknowledgements", "production_reconciliation_audit", "production_reconciliation_decisions",
        "production_reconciliation_evidence", "production_reconciliation_requests",
        "production_execution_slot", "production_task_operations", "production_task_events",
        "production_task_approvals", "production_tasks",
    ):
        connection.execute(f"DROP TABLE IF EXISTS {table}")


CAPABILITIES = {
    "agent_version": "test-client/1",
    "platform": "linux",
    "architecture": "x86_64",
    "features": ["snapshot-v1"],
}
CRASH_EXIT = 81
FILES = {"src/a.py": b"print('a')\n", "src/empty.py": b"", "b.py": b"pass\n"}

RECOVERABLE_BOUNDARIES = (
    "journaled", "staging_recorded",
    "entry_recorded", "partial_write", "partial_manifest", "after_file_sync",
    "tree_sealed", "sealed", "before_publication", "published", "metadata_pending",
)


def _store(data_root: str, limits: dict | None = None) -> SnapshotStore:
    database = MetadataDatabase(Path(data_root))
    return SnapshotStore(
        database, DistributedRegistry(database),
        SnapshotLimits(**limits) if limits is not None else None,
    )


def _crash_commit_at(data_root, principal, upload_id, boundary) -> None:
    store = _store(data_root)
    unrecorded = {"unrecorded_objects": "objects", "unrecorded_file": "objects/0001"}
    if boundary in unrecorded:
        record = snapshots_module._JournaledEntries.__setitem__

        def crash_before_record(entries, key, value):
            if key == unrecorded[boundary]:
                os._exit(CRASH_EXIT)
            record(entries, key, value)

        snapshots_module._JournaledEntries.__setitem__ = crash_before_record
    elif boundary in {"partial_write", "partial_manifest"}:
        write_all = store._write_all
        calls = 0

        def partial(descriptor, data):
            nonlocal calls
            calls += 1
            if boundary == "partial_manifest" and calls <= len(FILES):
                write_all(descriptor, data)
                return
            os.write(descriptor, data[: max(len(data) // 2, 1)])
            os.fsync(descriptor)
            os._exit(CRASH_EXIT)

        store._write_all = partial
    elif boundary == "tree_sealed":
        seal = store._seal_owned_directory

        def crash_after_seal(*args, **kwargs):
            seal(*args, **kwargs)
            os._exit(CRASH_EXIT)

        store._seal_owned_directory = crash_after_seal
    elif boundary == "after_file_sync":
        write_all = store._write_all
        calls: list[int] = []

        def after_first_object(descriptor, data):
            calls.append(1)
            if len(calls) == 2:
                os._exit(CRASH_EXIT)
            write_all(descriptor, data)

        store._write_all = after_first_object
    else:
        def hook(name):
            if name == boundary:
                os._exit(CRASH_EXIT)

        store._commit_boundary = hook
    store.commit(principal, upload_id)
    os._exit(70)


def _crash_recovery_at(data_root, mode) -> None:
    store = _store(data_root)
    if mode in {"unlink", "rmdir"}:
        remove = getattr(os, mode)

        def crash_after_remove(path, *args, **kwargs):
            remove(path, *args, **kwargs)
            os._exit(CRASH_EXIT)

        setattr(os, mode, crash_after_remove)
    else:
        def hook(name):
            if name == mode:
                os._exit(CRASH_EXIT)

        store._commit_boundary = hook
    store.cleanup()
    os._exit(70)


def _begin_in_process(data_root, limits, principal, project_id, binding_id, manifest, barrier, results) -> None:
    store = _store(data_root, limits)
    barrier.wait(10)
    try:
        store.begin(principal, project_id, binding_id, manifest)
        results.put("ok")
    except DistributedError as exc:
        results.put(exc.code)


def _manifest(files: dict[str, bytes]) -> list[dict[str, object]]:
    return [
        {
            "path": path, "file_type": "regular", "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for path, data in files.items()
    ]


def _run(target, *args, expected: int = CRASH_EXIT) -> None:
    process = multiprocessing.get_context("spawn").Process(target=target, args=args)
    try:
        process.start()
        process.join(20)
        if process.exitcode != expected:
            raise AssertionError(f"child exited with {process.exitcode}, expected {expected}")
    finally:
        if process.is_alive():
            process.terminate()
            process.join(5)


class SnapshotJournalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data_root = self.root / "data"
        self.database = MetadataDatabase(self.data_root)
        self.database.initialize()
        self.registry = DistributedRegistry(self.database)
        self.snapshots = SnapshotStore(self.database, self.registry)
        self.snapshots.initialize()
        self.key = Ed25519PrivateKey.generate()
        challenge = self.registry.create_pairing_challenge(now=1000)
        public_key = self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        signed = enrollment_message(challenge.challenge_id, challenge.secret, public_key, 1, CAPABILITIES)
        pending = self.registry.enroll(Enrollment(
            challenge.challenge_id, challenge.secret,
            base64.b64encode(public_key).decode("ascii"), 1, CAPABILITIES,
            base64.b64encode(self.key.sign(signed)).decode("ascii"),
        ), now=1001)
        self.device_id = pending.device_id
        self.credential = pending.credential
        self.project = self.registry.create_project("Journal project", "project-key-000002", now=1002)
        self.registry.authorize_device(self.device_id, now=1003)
        self.binding = self.registry.create_binding(
            str(self.project.project_id), self.device_id, "Laptop", now=1004,
        )
        nonce = secrets.token_urlsafe(18)
        message = device_request_message("GET", "/device/test", 1005, nonce, b"")
        self.principal = self.registry.authenticate_device(
            self.credential, self.device_id, "1005", nonce,
            base64.b64encode(self.key.sign(message)).decode("ascii"),
            "GET", "/device/test", b"", now=1005,
        )

    # Helpers -------------------------------------------------------------------------

    def begin(self, files: dict[str, bytes] = FILES, store: SnapshotStore | None = None) -> str:
        store = store or self.snapshots
        upload = store.begin(
            self.principal, str(self.project.project_id), str(self.binding.binding_id),
            _manifest(files),
        )
        return str(upload["upload_id"])

    def upload(self, files: dict[str, bytes] = FILES, store: SnapshotStore | None = None) -> str:
        store = store or self.snapshots
        upload_id = self.begin(files, store)
        for index, data in enumerate(files.values()):
            if data:
                store.accept_chunk(self.principal, upload_id, index, 0, data)
        return upload_id

    def journal_rows(self) -> list[sqlite3.Row]:
        with self.database.connect() as connection:
            return connection.execute("SELECT * FROM snapshot_commit_journal").fetchall()

    def committed_entries(self) -> set[str]:
        return {path.name for path in self.snapshots.snapshots.iterdir()}

    def restart(self, limits: SnapshotLimits | None = None) -> SnapshotStore:
        store = SnapshotStore(self.database, self.registry, limits)
        store.initialize()
        return store

    def upload_state(self, store: SnapshotStore, upload_id: str) -> str:
        return str(store.upload_status(self.principal, upload_id)["state"])

    def assert_snapshot_files(self, store: SnapshotStore, snapshot_id: str) -> None:
        objects = store.snapshots / snapshot_id / "objects"
        for index, data in enumerate(FILES.values()):
            self.assertEqual((objects / f"{index:04d}").read_bytes(), data)

    def crash_commit(self, boundary: str) -> str:
        upload_id = self.upload()
        _run(_crash_commit_at, str(self.data_root), self.principal, upload_id, boundary)
        return upload_id

    def file_count_limits(self, **changes) -> SnapshotLimits:
        return replace(self.snapshots.limits, **changes)

    def upload_charge(self, files: dict[str, bytes]) -> tuple[int, int]:
        validated, total = self.snapshots._validate_client_manifest(_manifest(files))
        manifest_json = canonical_json({"files": validated, "total_bytes": total}).decode("utf-8")
        return self.snapshots._upload_charge(validated, manifest_json)

    # Crash recovery ------------------------------------------------------------------

    def test_child_crash_at_each_recoverable_boundary_is_rolled_back(self) -> None:
        for boundary in RECOVERABLE_BOUNDARIES:
            with self.subTest(boundary=boundary):
                upload_id = self.crash_commit(boundary)
                self.assertEqual(len(self.journal_rows()), 1)
                restarted = self.restart()
                self.assertEqual(self.journal_rows(), [])
                self.assertEqual(self.committed_entries(), set())
                self.assertEqual(self.upload_state(restarted, upload_id), "receiving")
                with self.database.connect() as connection:
                    self.assertEqual(connection.execute(
                        "SELECT count(*) FROM snapshot_storage_entries WHERE owner_type = 'commit'",
                    ).fetchone()[0], 0)
                snapshot = restarted.commit(self.principal, upload_id)
                self.assert_snapshot_files(restarted, str(snapshot["snapshot_id"]))
                # Repeated restarts are idempotent and keep the committed snapshot.
                self.restart()
                self.restart()
                self.assert_snapshot_files(restarted, str(snapshot["snapshot_id"]))
                self.assertEqual(self.committed_entries(), {str(snapshot["snapshot_id"])})
                with self.database.connect() as connection:
                    connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
                restarted.expire(int(time.time()) + 10)
                self.assertEqual(self.committed_entries(), set())

    def test_crash_after_metadata_commit_keeps_snapshot_idempotently(self) -> None:
        upload_id = self.crash_commit("metadata_committed")
        self.assertEqual(self.journal_rows(), [])
        restarted = self.restart()
        self.assertEqual(self.upload_state(restarted, upload_id), "committed")
        snapshot = restarted.commit(self.principal, upload_id)
        self.assertEqual(self.committed_entries(), {str(snapshot["snapshot_id"])})
        self.assert_snapshot_files(restarted, str(snapshot["snapshot_id"]))
        self.assertFalse((restarted.uploads / upload_id).exists())

    def assert_quarantined_staging_preserved(self, upload_id: str, staging: Path) -> None:
        restarted = SnapshotStore(self.database, self.registry)
        for _ in range(2):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                restarted.initialize()
        self.assertTrue(staging.is_dir())
        self.assertEqual(list(staging.iterdir()), [])
        (row,) = self.journal_rows()
        self.assertIsNotNone(row["quarantined_at"])
        self.assertIsNone(row["staging_device"])
        with self.assertRaises(DistributedError) as conflict:
            restarted.commit(self.principal, upload_id)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        usage = restarted.storage_usage()
        self.assertGreaterEqual(usage["allocated_bytes"], row["charged_bytes"])
        other = self.upload({"other.py": b"x = 1\n"}, restarted)
        restarted.commit(self.principal, other)
        self.assertTrue(staging.is_dir())

    def test_unrecorded_empty_staging_is_quarantined_not_removed(self) -> None:
        # A crash between mkdir and recording its identity leaves only name and emptiness
        # as evidence, which cannot prove ownership.
        upload_id = self.crash_commit("staging_created")
        (staging,) = self.snapshots.snapshots.iterdir()
        self.assertTrue(staging.name.endswith(".tmp"))
        self.assert_quarantined_staging_preserved(upload_id, staging)

    def test_unrelated_empty_directory_at_staging_path_is_preserved(self) -> None:
        upload_id = self.crash_commit("journaled")
        (row,) = self.journal_rows()
        self.assertEqual(self.committed_entries(), set())
        planted = self.snapshots.snapshots / f".{row['snapshot_id']}.tmp"
        planted.mkdir(mode=0o700)
        planted_identity = (planted.stat().st_dev, planted.stat().st_ino)
        self.assert_quarantined_staging_preserved(upload_id, planted)
        self.assertEqual((planted.stat().st_dev, planted.stat().st_ino), planted_identity)

    def test_unrecorded_staging_with_foreign_entry_is_quarantined(self) -> None:
        upload_id = self.crash_commit("staging_created")
        (staging,) = self.snapshots.snapshots.iterdir()
        self.assertTrue(staging.name.endswith(".tmp"))
        (staging / "foreign.txt").write_bytes(b"keep")
        restarted = SnapshotStore(self.database, self.registry)
        for _ in range(2):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                restarted.initialize()
        self.assertTrue(staging.is_dir())
        (row,) = self.journal_rows()
        self.assertIsNotNone(row["quarantined_at"])
        with self.assertRaises(DistributedError) as conflict:
            restarted.commit(self.principal, upload_id)
        self.assertEqual(conflict.exception.code, "snapshot_storage_recovery_required")
        # The isolated quarantine is accounted for, so unrelated work continues.
        usage = restarted.storage_usage()
        self.assertGreaterEqual(usage["allocated_bytes"], row["charged_bytes"])
        self.assertEqual(usage["content_bytes"], 2 * row["content_bytes"])
        other = self.upload({"other.py": b"x = 1\n"}, restarted)
        restarted.commit(self.principal, other)
        self.assertEqual((staging / "foreign.txt").read_bytes(), b"keep")

    def test_non_empty_unrecorded_entry_is_quarantined(self) -> None:
        upload_id = self.crash_commit("unrecorded_file")
        (staging,) = self.snapshots.snapshots.iterdir()
        unrecorded = staging / "objects" / "0001"
        unrecorded.chmod(0o600)
        unrecorded.write_bytes(b"not created by an empty-before-record commit")
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            restarted = self.restart()
        self.assertEqual(unrecorded.read_bytes(), b"not created by an empty-before-record commit")
        self.assertEqual((staging / "objects" / "0000").read_bytes(), FILES["src/a.py"])
        with self.assertRaises(DistributedError):
            restarted.commit(self.principal, upload_id)

    def test_empty_unrecorded_entries_are_quarantined(self) -> None:
        for boundary in ("unrecorded_objects", "unrecorded_file"):
            with self.subTest(boundary=boundary):
                upload_id = self.crash_commit(boundary)
                row = next(row for row in self.journal_rows() if row["upload_id"] == upload_id)
                staging = self.snapshots.snapshots / f".{row['snapshot_id']}.tmp"
                inventory = {path.relative_to(staging) for path in staging.rglob("*")}
                with self.assertLogs("synai.web.snapshots", level="WARNING"):
                    restarted = self.restart()
                self.assertEqual({path.relative_to(staging) for path in staging.rglob("*")}, inventory)
                with self.assertRaises(DistributedError):
                    restarted.commit(self.principal, upload_id)
                self.assertIsNotNone(next(
                    row for row in self.journal_rows() if row["upload_id"] == upload_id
                )["quarantined_at"])

    def test_recovery_filesystem_error_quarantines_without_blocking(self) -> None:
        upload_id = self.crash_commit("sealed")
        (staging,) = self.snapshots.snapshots.iterdir()
        objects = staging / "objects"
        objects.chmod(0)
        self.addCleanup(lambda: objects.exists() and objects.chmod(0o700))
        restarted = SnapshotStore(self.database, self.registry)
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            restarted.initialize()
        (row,) = self.journal_rows()
        self.assertIsNotNone(row["quarantined_at"])
        # Startup survived, but an unmeasurable quarantine must still refuse admission.
        with self.assertRaises(DistributedError) as unbounded:
            self.begin({"other.py": b"x = 1\n"}, restarted)
        self.assertEqual(unbounded.exception.code, "snapshot_storage_unbounded")
        objects.chmod(0o500)
        restarted.cleanup()
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.upload_state(restarted, upload_id), "receiving")
        restarted.commit(self.principal, upload_id)

    def test_recovery_interrupted_by_second_crash_is_completed(self) -> None:
        for boundary in ("partial_write", "sealed", "metadata_pending"):
            for mode in ("recovery_validated", "unlink", "rmdir", "recovery_removed"):
                with self.subTest(boundary=boundary, mode=mode):
                    upload_id = self.crash_commit(boundary)
                    _run(_crash_recovery_at, str(self.data_root), mode)
                    self.assertEqual(len(self.journal_rows()), 1)
                    self.assertIsNotNone(self.journal_rows()[0]["recovery_contents_json"])
                    restarted = self.restart()
                    self.assertEqual(self.journal_rows(), [])
                    self.assertEqual(self.committed_entries(), set())
                    snapshot = restarted.commit(self.principal, upload_id)
                    self.assert_snapshot_files(restarted, str(snapshot["snapshot_id"]))
                    with self.database.connect() as connection:
                        connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
                    restarted.expire(int(time.time()) + 10)

    def test_in_process_failures_clean_owned_staging_and_reopen_upload(self) -> None:
        for boundary in ("staging_recorded", "sealed", "published", "metadata_pending"):
            with self.subTest(boundary=boundary):
                upload_id = self.upload()

                def fail(name, boundary=boundary):
                    if name == boundary:
                        raise OSError("injected failure")

                with mock.patch.object(self.snapshots, "_commit_boundary", side_effect=fail):
                    with self.assertRaises(OSError):
                        self.snapshots.commit(self.principal, upload_id)
                self.assertEqual(self.journal_rows(), [])
                self.assertEqual(self.committed_entries(), set())
                self.assertEqual(self.upload_state(self.snapshots, upload_id), "receiving")
                snapshot = self.snapshots.commit(self.principal, upload_id)
                self.assert_snapshot_files(self.snapshots, str(snapshot["snapshot_id"]))
                with self.database.connect() as connection:
                    connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
                self.snapshots.expire(int(time.time()) + 10)

    def test_uncertain_journal_creation_is_resolved_from_durable_state(self) -> None:
        upload_id = self.upload()
        original_connect = self.database.connect

        @contextlib.contextmanager
        def uncertain_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        journal = connection.execute(
                            "SELECT phase FROM snapshot_commit_journal",
                        ).fetchone()
                        connection.commit()
                        if journal is not None and journal["phase"] == "reserved":
                            raise sqlite3.OperationalError("injected post-commit uncertainty")

                yield ConnectionProxy()

        with mock.patch.object(self.database, "connect", side_effect=uncertain_connect):
            with self.assertRaises(sqlite3.OperationalError):
                self.snapshots.commit(self.principal, upload_id)
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.upload_state(self.snapshots, upload_id), "receiving")
        self.snapshots.commit(self.principal, upload_id)

    def test_failed_metadata_commit_removes_published_snapshot(self) -> None:
        upload_id = self.upload()
        original_connect = self.database.connect

        @contextlib.contextmanager
        def failing_connect():
            with original_connect() as connection:
                class ConnectionProxy:
                    def __getattr__(self, name):
                        return getattr(connection, name)

                    def commit(self):
                        pending = connection.execute(
                            "SELECT state FROM snapshot_uploads WHERE upload_id = ?", (upload_id,),
                        ).fetchone()
                        if pending is not None and pending["state"] == "committed":
                            raise sqlite3.OperationalError("injected commit failure")
                        connection.commit()

                yield ConnectionProxy()

        with mock.patch.object(self.database, "connect", side_effect=failing_connect):
            with self.assertRaises(sqlite3.OperationalError):
                self.snapshots.commit(self.principal, upload_id)
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.committed_entries(), set())
        self.assertEqual(self.upload_state(self.snapshots, upload_id), "receiving")

    # Ownership evidence -------------------------------------------------------------

    def _tamper_and_assert_preserved(self, tamper, boundary="sealed") -> None:
        upload_id = self.crash_commit(boundary)
        (staging,) = self.snapshots.snapshots.iterdir()
        (original_row,) = self.journal_rows()
        preserved = tamper(staging)
        restarted = SnapshotStore(self.database, self.registry)
        for _ in range(2):
            with self.assertLogs("synai.web.snapshots", level="WARNING") as logs:
                restarted.initialize()
                for path, data in preserved.items():
                    self.assertEqual(path.read_bytes(), data)
                (row,) = self.journal_rows()
                self.assertIsNotNone(row["quarantined_at"])
                self.assertIsNone(row["recovery_contents_json"])
                for key in ("phase", "manifest_digest", "content_bytes", "charged_bytes", "charged_inodes"):
                    self.assertEqual(row[key], original_row[key])
            self.assertTrue(logs.output)
        self.assertEqual(self.upload_state(restarted, upload_id), "committing")
        usage = restarted.storage_usage()
        self.assertEqual(usage["content_bytes"], 2 * original_row["content_bytes"])
        self.assertEqual(usage["temporary_bytes"], 2 * original_row["content_bytes"])
        self.assertGreaterEqual(usage["allocated_bytes"], original_row["charged_bytes"])
        self.assertGreaterEqual(usage["inodes"], original_row["charged_inodes"])
        with self.assertRaises(DistributedError):
            restarted.commit(self.principal, upload_id)
        other = self.upload({"other.py": b"x = 1\n"}, restarted)
        restarted.commit(self.principal, other)
        for path, data in preserved.items():
            self.assertEqual(path.read_bytes(), data)

    def test_unknown_file_in_staging_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            staging.chmod(0o700)
            unknown = staging / "unknown.txt"
            unknown.write_bytes(b"operator data")
            return {unknown: b"operator data", staging / "objects" / "0000": FILES["src/a.py"]}

        self._tamper_and_assert_preserved(tamper)

    def test_symlink_replacing_staging_does_not_reach_target(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_bytes(b"keep")

        def tamper(staging: Path) -> dict[Path, bytes]:
            staging.chmod(0o700)
            staging.rename(self.root / "moved")
            staging.symlink_to(outside, target_is_directory=True)
            return {outside / "keep.txt": b"keep"}

        self._tamper_and_assert_preserved(tamper)

    def test_substituted_descendant_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            objects = staging / "objects"
            objects.chmod(0o700)
            target = objects / "0000"
            target.unlink()
            target.write_bytes(b"substitute")
            target.chmod(0o400)
            return {target: b"substitute"}

        self._tamper_and_assert_preserved(tamper)

    def test_substituted_descendant_with_distinct_inode_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            objects = staging / "objects"
            objects.chmod(0o700)
            target = objects / "0000"
            original = target.stat()
            target.rename(self.root / "retained-original")
            target.write_bytes(b"substitute")
            self.assertNotEqual(target.stat().st_ino, original.st_ino)
            target.chmod(0o400)
            return {target: b"substitute"}

        self._tamper_and_assert_preserved(tamper)

    def test_recreated_file_with_reused_journal_identity_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            objects = staging / "objects"
            objects.chmod(0o700)
            target = objects / "0000"
            target.unlink()
            target.write_bytes(b"short")
            target.chmod(0o400)
            info = target.stat()
            (row,) = self.journal_rows()
            # Model inode reuse deterministically, regardless of allocator behavior.
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE snapshot_storage_entries SET device = ?, inode = ? "
                    "WHERE owner_type = 'commit' AND owner_id = ? AND path = 'objects/0000'",
                    (str(info.st_dev), str(info.st_ino), row["snapshot_id"]),
                )
            return {target: b"short"}

        self._tamper_and_assert_preserved(tamper)

    def test_root_inode_change_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            staging.chmod(0o700)
            staging.rename(self.root / "moved")
            staging.mkdir(mode=0o700)
            planted = staging / "planted.txt"
            planted.write_bytes(b"planted")
            return {planted: b"planted"}

        self._tamper_and_assert_preserved(tamper)

    def test_modified_full_length_content_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            target = staging / "objects" / "0000"
            target.chmod(0o600)
            data = b"X" * len(FILES["src/a.py"])
            target.write_bytes(data)
            target.chmod(0o400)
            return {target: data}

        self._tamper_and_assert_preserved(tamper)

    def test_shortened_sealed_content_retaining_inode_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            target = staging / "objects" / "0000"
            before = target.stat()
            target.chmod(0o600)
            target.write_bytes(b"short")
            target.chmod(0o400)
            self.assertEqual(
                (target.stat().st_dev, target.stat().st_ino),
                (before.st_dev, before.st_ino),
            )
            return {target: b"short"}

        self._tamper_and_assert_preserved(tamper)

    def test_incomplete_sealed_inventory_is_preserved(self) -> None:
        def tamper(staging: Path) -> dict[Path, bytes]:
            objects = staging / "objects"
            objects.chmod(0o700)
            (objects / "0001").unlink()
            return {objects / "0000": FILES["src/a.py"]}

        self._tamper_and_assert_preserved(tamper)

    def test_shortened_published_content_is_preserved(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            target = root / "objects" / "0000"
            target.chmod(0o600)
            target.write_bytes(b"short")
            target.chmod(0o400)
            return {target: b"short"}

        self._tamper_and_assert_preserved(tamper, "metadata_pending")

    def test_sealed_tree_before_phase_advance_requires_complete_content(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            target = root / "manifest.json"
            data = target.read_bytes()[:10]
            target.chmod(0o600)
            target.write_bytes(data)
            target.chmod(0o400)
            return {target: data}

        self._tamper_and_assert_preserved(tamper, "tree_sealed")

    def test_incomplete_published_inventory_is_preserved(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            root.chmod(0o700)
            (root / "manifest.json").unlink()
            return {root / "objects" / "0000": FILES["src/a.py"]}

        self._tamper_and_assert_preserved(tamper, "metadata_pending")

    def test_sealed_inventory_missing_durable_record_is_preserved(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            (row,) = self.journal_rows()
            root.chmod(0o700)
            (root / "manifest.json").unlink()
            with self.database.connect() as connection:
                connection.execute(
                    "DELETE FROM snapshot_storage_entries WHERE owner_type = 'commit' "
                    "AND owner_id = ? AND path = 'manifest.json'", (row["snapshot_id"],),
                )
            return {root / "objects" / "0000": FILES["src/a.py"]}

        self._tamper_and_assert_preserved(tamper)

    def test_modified_staging_partial_write_is_preserved(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            target = root / "objects" / "0000"
            target.chmod(0o600)
            target.write_bytes(b"wrong")
            target.chmod(0o400)
            return {target: b"wrong"}

        self._tamper_and_assert_preserved(tamper, "partial_write")

    def test_staging_partial_with_changed_upload_source_is_preserved(self) -> None:
        def tamper(root: Path) -> dict[Path, bytes]:
            (row,) = self.journal_rows()
            source = self.snapshots.uploads / row["upload_id"] / "file-0000.part"
            source.write_bytes(b"X" * len(FILES["src/a.py"]))
            target = root / "objects" / "0000"
            return {source: source.read_bytes(), target: target.read_bytes()}

        self._tamper_and_assert_preserved(tamper, "partial_write")

    def test_revalidated_partial_write_cannot_be_shortened_again(self) -> None:
        upload_id = self.crash_commit("partial_write")
        (root,) = self.snapshots.snapshots.iterdir()
        target = root / "objects" / "0000"
        original = target.read_bytes()
        _run(_crash_recovery_at, str(self.data_root), "recovery_validated")
        (row,) = self.journal_rows()
        marker = row["recovery_contents_json"]
        self.assertIsNotNone(marker)
        target.chmod(0o600)
        target.write_bytes(original[:1])
        target.chmod(0o400)
        for _ in range(2):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                restarted = self.restart()
            self.assertEqual(target.read_bytes(), original[:1])
            (row,) = self.journal_rows()
            self.assertEqual(row["recovery_contents_json"], marker)
            self.assertIsNotNone(row["quarantined_at"])
            self.assertEqual(self.upload_state(restarted, upload_id), "committing")
            self.assertGreaterEqual(restarted.storage_usage()["allocated_bytes"], row["charged_bytes"])

    def test_sealed_in_process_failure_preserves_altered_content(self) -> None:
        upload_id = self.upload()
        altered: list[Path] = []

        def fail(name):
            if name == "sealed":
                (root,) = self.snapshots.snapshots.iterdir()
                target = root / "objects" / "0000"
                target.chmod(0o600)
                target.write_bytes(b"short")
                target.chmod(0o400)
                altered.append(target)
                raise OSError("injected failure after alteration")

        with mock.patch.object(self.snapshots, "_commit_boundary", side_effect=fail):
            with self.assertRaises(DistributedError) as refused:
                self.snapshots.commit(self.principal, upload_id)
        self.assertEqual(refused.exception.code, "snapshot_storage_recovery_required")
        self.assertEqual(altered[0].read_bytes(), b"short")
        (row,) = self.journal_rows()
        self.assertIsNotNone(row["quarantined_at"])
        self.assertIsNone(row["recovery_contents_json"])

    def test_content_change_between_validation_and_unlink_is_preserved(self) -> None:
        self.crash_commit("sealed")
        (root,) = self.snapshots.snapshots.iterdir()
        target = root / "objects" / "0000"

        def tamper(name):
            if name == "recovery_validated":
                target.chmod(0o600)
                target.write_bytes(b"X" * len(FILES["src/a.py"]))
                target.chmod(0o400)

        restarted = SnapshotStore(self.database, self.registry)
        with mock.patch.object(restarted, "_commit_boundary", side_effect=tamper):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                restarted.initialize()
        self.assertEqual(target.read_bytes(), b"X" * len(FILES["src/a.py"]))
        (row,) = self.journal_rows()
        self.assertIsNotNone(row["quarantined_at"])
        self.assertIsNotNone(row["recovery_contents_json"])

    def test_missing_sealed_root_requires_operator_review(self) -> None:
        self.crash_commit("sealed")
        (root,) = self.snapshots.snapshots.iterdir()
        original = self.snapshots._entry_info

        def absent(path):
            if path in {root, self.snapshots.snapshots / self.journal_rows()[0]["snapshot_id"]}:
                return None
            return original(path)

        with mock.patch.object(SnapshotStore, "_entry_info", side_effect=absent):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                self.restart()
        self.assertEqual((root / "objects" / "0000").read_bytes(), FILES["src/a.py"])
        self.assertIsNotNone(self.journal_rows()[0]["quarantined_at"])

    def test_quarantine_keeps_upload_source_past_deadline_until_recovery(self) -> None:
        upload_id = self.crash_commit("partial_write")
        (root,) = self.snapshots.snapshots.iterdir()
        target = root / "objects" / "0000"
        partial = target.read_bytes()
        uploaded = self.snapshots.uploads / upload_id / "file-0000.part"
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE snapshot_uploads SET deadline = 0 WHERE upload_id = ?", (upload_id,),
            )
        with mock.patch.object(
            self.snapshots, "_check_commit_contents", side_effect=OSError("transient read failure"),
        ):
            with self.assertLogs("synai.web.snapshots", level="WARNING"):
                self.snapshots.cleanup()
        self.assertEqual(uploaded.read_bytes(), FILES["src/a.py"])
        self.assertEqual(target.read_bytes(), partial)
        with self.database.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT state FROM snapshot_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()[0], "committing")
        self.assertIsNotNone(self.journal_rows()[0]["quarantined_at"])
        self.snapshots.cleanup()
        self.assertEqual(self.journal_rows(), [])
        with self.database.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT state FROM snapshot_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()[0], "expired")
        self.assertFalse(root.exists())
        self.assertFalse(uploaded.exists())
        self.assertEqual(self.snapshots.storage_usage()["inodes"], 0)

    def test_forged_journal_identity_cannot_delete_planted_directory(self) -> None:
        upload_id = self.upload()
        snapshot_id = os.urandom(16).hex()
        planted = self.snapshots.snapshots / f".{snapshot_id}.tmp"
        planted.mkdir(mode=0o700)
        (planted / "objects").mkdir(mode=0o700)
        (planted / "objects" / "0000").write_bytes(FILES["src/a.py"])
        info = planted.lstat()
        manifest = canonical_json({"snapshot_id": snapshot_id, "files": [], "total_bytes": 0})
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE snapshot_uploads SET state = 'committing' WHERE upload_id = ?", (upload_id,),
            )
            # Journal claims the planted root but no descendant ownership was ever recorded.
            connection.execute(
                "INSERT INTO snapshot_commit_journal(snapshot_id, upload_id, phase, manifest_json, "
                "manifest_digest, content_bytes, charged_bytes, charged_inodes, staging_device, "
                "staging_inode, created_at) VALUES (?, ?, 'staging', ?, ?, 0, 0, 0, ?, ?, 0)",
                (
                    snapshot_id, upload_id, manifest.decode("utf-8"),
                    hashlib.sha256(manifest).hexdigest(), str(info.st_dev), str(info.st_ino),
                ),
            )
            connection.execute(
                "INSERT INTO snapshot_storage_entries(owner_type, owner_id, path, kind, device, "
                "inode) VALUES ('commit', ?, '', 'directory', ?, ?)",
                (snapshot_id, str(info.st_dev), str(info.st_ino)),
            )
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.cleanup()
        self.assertEqual((planted / "objects" / "0000").read_bytes(), FILES["src/a.py"])
        self.assertIsNotNone(self.journal_rows()[0]["quarantined_at"])

    def test_legacy_unjournaled_staging_refuses_admission(self) -> None:
        legacy = self.snapshots.snapshots / f".{os.urandom(16).hex()}.tmp"
        legacy.mkdir(mode=0o700)
        (legacy / "manifest.json").write_bytes(b"{}")
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.cleanup()
        with self.assertRaises(DistributedError) as refused:
            self.begin()
        self.assertEqual(refused.exception.code, "snapshot_storage_recovery_required")
        self.assertEqual((legacy / "manifest.json").read_bytes(), b"{}")

    # Accounting and admission -------------------------------------------------------

    def test_allocation_limit_boundary_is_exact(self) -> None:
        charge = self.upload_charge(FILES)
        self.snapshots.limits = self.file_count_limits(max_storage_allocation_bytes=2 * charge[0])
        self.begin()
        self.begin()
        self.assertEqual(self.snapshots.storage_usage()["allocated_bytes"], 2 * charge[0])
        with self.assertRaises(DistributedError) as full:
            self.begin()
        self.assertEqual(full.exception.code, "snapshot_storage_full")
        self.assertEqual(len(list(self.snapshots.uploads.iterdir())), 2)

    def test_inode_limit_counts_zero_byte_files_and_max_file_count(self) -> None:
        empty = {f"empty{index}.py": b"" for index in range(4)}
        self.assertEqual(self.upload_charge(empty)[1], 5)
        self.snapshots.limits = self.file_count_limits(max_files=4, max_storage_inodes=5)
        self.begin(empty)
        self.assertEqual(self.snapshots.storage_usage()["inodes"], 5)
        self.snapshots.limits = self.file_count_limits(max_files=4, max_storage_inodes=9)
        with self.assertRaises(DistributedError) as full:
            self.begin(empty)
        self.assertEqual(full.exception.code, "snapshot_inode_quota_full")
        with self.assertRaises(DistributedError) as too_many:
            self.begin({**empty, "extra.py": b""})
        self.assertNotEqual(too_many.exception.code, "snapshot_inode_quota_full")

    def test_commit_reserves_duplicate_staging_copy(self) -> None:
        total = sum(len(data) for data in FILES.values())
        upload_id = self.upload()
        self.snapshots.limits = self.file_count_limits(max_temporary_bytes=2 * total - 1)
        with self.assertRaises(DistributedError) as full:
            self.snapshots.commit(self.principal, upload_id)
        self.assertEqual(full.exception.code, "temporary_storage_full")
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.upload_state(self.snapshots, upload_id), "receiving")
        self.snapshots.limits = self.file_count_limits(max_temporary_bytes=2 * total)
        self.snapshots.commit(self.principal, upload_id)

    def test_source_view_admission_is_charged(self) -> None:
        upload_id = self.upload()
        snapshot = self.snapshots.commit(self.principal, upload_id)
        snapshot_id = str(snapshot["snapshot_id"])
        before = self.snapshots.storage_usage()
        view_charge = self.snapshots._view_charge(
            self.snapshots._validate_client_manifest(_manifest(FILES))[0],
        )
        self.snapshots.limits = self.file_count_limits(
            max_storage_inodes=before["inodes"] + view_charge[1] - 1,
        )
        with self.assertRaises(DistributedError) as full:
            self.snapshots.open_source(str(self.project.project_id), snapshot_id)
        self.assertEqual(full.exception.code, "snapshot_inode_quota_full")
        self.assertEqual(list(self.snapshots.views.iterdir()), [])
        self.snapshots.limits = self.file_count_limits(
            max_storage_inodes=before["inodes"] + view_charge[1],
        )
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id) as source:
            self.assertEqual(source.index.read_source("b.py").text, "pass\n")
        self.assertEqual(self.snapshots.storage_usage()["inodes"], before["inodes"] + view_charge[1])

    def test_retention_expired_snapshot_is_charged_until_removed(self) -> None:
        snapshot = self.snapshots.commit(self.principal, self.upload())
        usage = self.snapshots.storage_usage()
        with self.database.connect() as connection:
            connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
        self.assertEqual(self.snapshots.storage_usage(), usage)
        self.snapshots.expire(int(time.time()) + 10)
        self.assertFalse((self.snapshots.snapshots / str(snapshot["snapshot_id"])).exists())
        self.assertEqual(self.snapshots.storage_usage()["inodes"], 0)

    def test_quarantined_expired_snapshot_is_measured(self) -> None:
        snapshot_id = str(self.snapshots.commit(self.principal, self.upload())["snapshot_id"])
        charged = self.snapshots.storage_usage()
        directory = self.snapshots.snapshots / snapshot_id
        directory.chmod(0o700)
        for index in range(20):
            (directory / f"extra-{index}").write_bytes(b"")
        with self.database.connect() as connection:
            connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.expire(int(time.time()) + 10)
        self.assertTrue(directory.exists())
        usage = self.snapshots.storage_usage()
        self.assertGreaterEqual(usage["inodes"], charged["inodes"] + 20)

    def test_retained_view_of_expired_snapshot_is_measured(self) -> None:
        snapshot_id = str(self.snapshots.commit(self.principal, self.upload())["snapshot_id"])
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id):
            pass
        view = self.snapshots.views / snapshot_id
        before = self.snapshots.storage_usage()
        view.chmod(0o700)
        for index in range(20):
            (view / f"foreign-{index}").write_bytes(b"")
        with self.database.connect() as connection:
            connection.execute("UPDATE immutable_snapshots SET expires_at = 0")
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.snapshots.expire(int(time.time()) + 10)
        self.assertTrue((view / "foreign-0").exists())
        self.assertGreaterEqual(self.snapshots.storage_usage()["inodes"], 20)
        self.assertGreater(self.snapshots.storage_usage()["inodes"], before["inodes"] - 1)

    def test_both_journal_locations_are_summed(self) -> None:
        self.crash_commit("sealed")
        (staging,) = self.snapshots.snapshots.iterdir()
        snapshot_id = staging.name[1:-4]
        before = self.snapshots.storage_usage()["inodes"]
        planted = self.snapshots.snapshots / snapshot_id
        planted.mkdir(mode=0o700)
        for index in range(30):
            (planted / f"planted-{index}").write_bytes(b"")
        with self.assertLogs("synai.web.snapshots", level="WARNING"):
            self.restart()
        self.assertTrue(staging.exists())
        self.assertEqual(len(list(planted.iterdir())), 30)
        self.assertGreaterEqual(self.snapshots.storage_usage()["inodes"], before + 31)

    def test_store_root_extras_are_charged(self) -> None:
        before = self.snapshots.storage_usage()["inodes"]
        (self.snapshots.root / "stray").write_bytes(b"")
        self.assertEqual(self.snapshots.storage_usage()["inodes"], before + 1)

    def test_unaccounted_storage_refuses_admission(self) -> None:
        upload_id = self.begin()
        for value in (None, 2**62 + 1):
            with self.subTest(value=value):
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE snapshot_uploads SET charged_bytes = ? WHERE upload_id = ?",
                        (value, upload_id),
                    )
                with self.assertRaises(DistributedError) as invalid:
                    self.begin({"other.py": b"x"})
                self.assertEqual(invalid.exception.code, "snapshot_storage_accounting_invalid")

    def test_unbounded_quarantine_refuses_admission(self) -> None:
        upload_id = self.begin()
        directory = self.snapshots.uploads / upload_id
        with self.database.connect() as connection:
            connection.execute("UPDATE snapshot_uploads SET state = 'expired' WHERE upload_id = ?", (upload_id,))
        with mock.patch("synai.web.snapshots._OBSERVATION_ENTRY_LIMIT", 2):
            with self.assertRaises(DistributedError) as unbounded:
                self.begin({"other.py": b"x"})
        self.assertEqual(unbounded.exception.code, "snapshot_storage_unbounded")
        self.assertTrue(directory.exists())

    def test_concurrent_threads_compete_for_final_capacity(self) -> None:
        charge = self.upload_charge(FILES)
        limits = self.file_count_limits(max_storage_allocation_bytes=charge[0])
        stores = [SnapshotStore(self.database, self.registry, limits) for _ in range(6)]
        barrier = threading.Barrier(len(stores))
        results: list[str] = []

        def attempt(store: SnapshotStore) -> None:
            barrier.wait(10)
            try:
                self.begin(store=store)
                results.append("ok")
            except DistributedError as exc:
                results.append(exc.code)

        threads = [threading.Thread(target=attempt, args=(store,)) for store in stores]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(sorted(results), ["ok"] + ["snapshot_storage_full"] * 5)
        self.assertEqual(len(list(self.snapshots.uploads.iterdir())), 1)

    def test_concurrent_processes_compete_for_final_capacity(self) -> None:
        charge = self.upload_charge(FILES)
        limits = asdict(self.file_count_limits(max_storage_allocation_bytes=charge[0]))
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(4)
        results = context.Queue()
        processes = [
            context.Process(target=_begin_in_process, args=(
                str(self.data_root), limits, self.principal, str(self.project.project_id),
                str(self.binding.binding_id), _manifest(FILES), barrier, results,
            ))
            for _ in range(4)
        ]
        try:
            for process in processes:
                process.start()
            outcomes = sorted(results.get(timeout=30) for _ in processes)
        finally:
            for process in processes:
                process.join(10)
                if process.is_alive():
                    process.terminate()
        self.assertEqual(outcomes, ["ok"] + ["snapshot_storage_full"] * 3)
        self.assertEqual(len(list(self.snapshots.uploads.iterdir())), 1)

    def test_expiry_waits_for_in_flight_publication(self) -> None:
        upload_id = self.upload()
        published = threading.Event()
        release = threading.Event()
        order: list[str] = []

        def pause(name):
            if name == "published":
                published.set()
                release.wait(10)
                order.append("commit-resumed")

        other = SnapshotStore(self.database, self.registry)

        def expire() -> None:
            other.expire(int(time.time()) + 10**8)
            order.append("expired")

        with mock.patch.object(self.snapshots, "_commit_boundary", side_effect=pause):
            committer = threading.Thread(
                target=lambda: order.append(str(self.snapshots.commit(self.principal, upload_id)["state"])),
            )
            committer.start()
            self.assertTrue(published.wait(10))
            expirer = threading.Thread(target=expire)
            expirer.start()
            time.sleep(0.3)
            self.assertNotIn("expired", order)
            release.set()
            committer.join(10)
            expirer.join(10)
        self.assertEqual(order, ["commit-resumed", "available", "expired"])
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.committed_entries(), set())

    # Migration ----------------------------------------------------------------------

    def test_v10_migration_is_a_no_op_after_a_concurrent_upgrade(self) -> None:
        with self.database.connect() as connection:
            MetadataDatabase._migrate_to_snapshot_commit_journal_v10(connection)
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )

    def test_v10_pending_commit_requires_fresh_recovery_validation(self) -> None:
        upload_id = self.crash_commit("sealed")
        with self.database.connect() as connection:
            connection.execute("ALTER TABLE snapshot_commit_journal DROP COLUMN recovery_contents_json")
            _drop_v12_schema(connection)
            connection.execute("PRAGMA user_version = 10")
        self.database.initialize()
        self.assertIsNone(self.journal_rows()[0]["recovery_contents_json"])
        with self.database.connect() as connection:
            MetadataDatabase._migrate_to_snapshot_recovery_v11(connection)
        restarted = self.restart()
        self.assertEqual(self.journal_rows(), [])
        self.assertEqual(self.upload_state(restarted, upload_id), "receiving")

    def test_v9_rows_are_backfilled_with_conservative_charges(self) -> None:
        upload_id = self.upload()
        snapshot_id = str(self.snapshots.commit(self.principal, upload_id)["snapshot_id"])
        with self.snapshots.open_source(str(self.project.project_id), snapshot_id):
            pass
        pending = self.begin({"other.py": b"x"})
        expected = self.snapshots.storage_usage()
        with self.database.connect() as connection:
            connection.execute("DROP TABLE snapshot_commit_journal")
            for table in ("snapshot_uploads", "immutable_snapshots", "snapshot_view_staging", "snapshot_views"):
                for column in ("charged_bytes", "charged_inodes"):
                    connection.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
            _drop_v12_schema(connection)
            connection.execute("PRAGMA user_version = 9")
        self.database.initialize()
        with self.database.connect() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                MetadataDatabase.SCHEMA_VERSION,
            )
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM snapshot_uploads WHERE charged_bytes IS NULL",
            ).fetchone()[0], 2)
        restarted = self.restart()
        self.assertEqual(restarted.storage_usage(), expected)
        restarted.accept_chunk(self.principal, pending, 0, 0, b"x")
        restarted.commit(self.principal, pending)


if __name__ == "__main__":
    unittest.main()

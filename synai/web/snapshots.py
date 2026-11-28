from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import hmac
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
import tokenize
import unicodedata
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from synai.intelligence import RepositoryIndex
from synai.intelligence.index import _SyntaxBudgetExceeded, _SyntaxRecordBudget, _read_workspace_bytes
from synai.storage import checked_path
from synai.web.activity import append_project_activity
from synai.web.database import MetadataDatabase
from synai.web.distributed import (
    DevicePrincipal,
    DistributedError,
    DistributedRegistry,
    canonical_json,
)


_MAX_SNAPSHOT_SYNTAX_TOKENS = 200_000
_MAX_SNAPSHOT_SYNTAX_RECORDS = 20_000
_MAX_SNAPSHOT_SYNTAX_RECORD_CHARS = 8 * 1024 * 1024
_MAX_SNAPSHOT_IDENTIFIER_CHARS = 512
_RENAME_NOREPLACE = 1

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SnapshotLimits:
    max_files: int = 500
    max_file_bytes: int = 1024 * 1024
    max_total_bytes: int = 64 * 1024 * 1024
    max_path_depth: int = 16
    max_path_length: int = 512
    max_chunk_bytes: int = 256 * 1024
    max_concurrent_uploads_per_device: int = 4
    max_concurrent_uploads_total: int = 64
    max_temporary_bytes: int = 256 * 1024 * 1024
    max_storage_bytes: int = 1024 * 1024 * 1024
    upload_deadline_seconds: int = 60 * 60
    retention_seconds: int = 30 * 24 * 60 * 60

    def validate(self) -> None:
        values = (
            self.max_files, self.max_file_bytes, self.max_total_bytes,
            self.max_path_depth, self.max_path_length, self.max_chunk_bytes,
            self.max_concurrent_uploads_per_device, self.max_concurrent_uploads_total,
            self.max_temporary_bytes,
            self.max_storage_bytes, self.upload_deadline_seconds, self.retention_seconds,
        )
        if any(type(value) is not int or value <= 0 for value in values):
            raise ValueError("Snapshot limits must be positive integers")
        if (
            self.max_files > 10_000 or self.max_file_bytes > 1024 * 1024
            or self.max_total_bytes > 512 * 1024 * 1024
            or self.max_path_depth > 32 or self.max_path_length > 4096
            or self.max_chunk_bytes > 1024 * 1024
            or self.max_temporary_bytes > 2 * 1024 * 1024 * 1024
            or self.max_storage_bytes > 16 * 1024 * 1024 * 1024
            or self.max_concurrent_uploads_per_device > 64
            or self.max_concurrent_uploads_total > 512
            or self.upload_deadline_seconds > 24 * 60 * 60
            or self.retention_seconds > 365 * 24 * 60 * 60
        ):
            raise ValueError("Snapshot limits exceed hard safety bounds")


class SnapshotStore:
    """Private bounded uploads and immutable content, separate from other Core data."""

    def __init__(
        self,
        database: MetadataDatabase,
        registry: DistributedRegistry,
        limits: SnapshotLimits | None = None,
    ) -> None:
        self.database = database
        self.registry = registry
        self.limits = limits or SnapshotLimits()
        self.limits.validate()
        self.root = checked_path(database.storage.root / "web-snapshots")
        self.uploads = checked_path(self.root / "uploads")
        self.snapshots = checked_path(self.root / "committed")
        self.views = checked_path(self.root / "source-views")
        self._lock = threading.RLock()

    def initialize(self) -> None:
        self._private_directory(self.root)
        self._private_directory(self.uploads)
        self._private_directory(self.snapshots)
        self._private_directory(self.views)
        self.cleanup()

    @contextmanager
    def _view_lifecycle_lock(
        self, cancellation: threading.Event | None = None,
    ) -> Iterator[None]:
        descriptor = os.open(
            self.views, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
        )
        try:
            if cancellation is None:
                fcntl.flock(descriptor, fcntl.LOCK_EX)
            else:
                while True:
                    if cancellation.is_set():
                        raise InterruptedError("Snapshot source capture cancelled")
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        cancellation.wait(0.05)
                if cancellation.is_set():
                    raise InterruptedError("Snapshot source capture cancelled")
            info, current = os.fstat(descriptor), self.views.lstat()
            if (
                not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino)
            ):
                raise DistributedError(
                    "snapshot_view_recovery_required", "Source view directory changed.", 409,
                )
            yield
        finally:
            os.close(descriptor)

    def begin(
        self,
        principal: DevicePrincipal,
        project_id: str,
        binding_id: str,
        manifest: object,
        idempotency_key: str | None = None,
        now: int | None = None,
    ) -> dict[str, object]:
        timestamp = int(time.time()) if now is None else now
        self.cleanup(timestamp)
        self.registry.require_binding(project_id, str(principal.device_id), binding_id, timestamp)
        files, total = self._validate_client_manifest(manifest)
        idempotency_key = idempotency_key or os.urandom(24).hex()
        if (
            not isinstance(idempotency_key, str)
            or not 16 <= len(idempotency_key) <= 128
            or any(not (ch.isascii() and (ch.isalnum() or ch in "-_")) for ch in idempotency_key)
        ):
            raise DistributedError("idempotency_key_invalid", "Upload idempotency key is invalid.", 422)
        manifest_json = canonical_json({"files": files, "total_bytes": total}).decode("utf-8")
        idempotency_hash = hashlib.sha256(idempotency_key.encode("ascii")).hexdigest()
        with self.database.connect() as connection:
            existing = connection.execute(
                "SELECT * FROM snapshot_uploads WHERE device_id = ? AND idempotency_key_hash = ?",
                (str(principal.device_id), idempotency_hash),
            ).fetchone()
        if existing is not None:
            if (
                existing["project_id"] != project_id
                or existing["binding_id"] != binding_id
                or not hmac.compare_digest(existing["manifest_json"], manifest_json)
            ):
                raise DistributedError("idempotency_conflict", "Upload idempotency key was already used for different content.", 409)
            if existing["state"] == "expired":
                raise DistributedError("upload_expired", "Snapshot upload deadline has passed.", 410)
            return self._upload_summary(existing, reused=True)
        upload_id = os.urandom(16).hex()
        directory = self.uploads / upload_id
        with self._lock, self._view_lifecycle_lock():
            try:
                directory.mkdir(mode=0o700)
            except FileExistsError as exc:
                raise DistributedError(
                    "snapshot_storage_recovery_required",
                    "Snapshot upload directory already exists.",
                    409,
                ) from exc
            directory_info = directory.lstat()
            entries: dict[str, tuple[str, str, str]] = {}
            try:
                for index, _ in enumerate(files):
                    path = directory / f"file-{index:04d}.part"
                    descriptor = os.open(
                        path,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                        0o600,
                    )
                    try:
                        info = os.fstat(descriptor)
                        entries[path.name] = ("file", str(info.st_dev), str(info.st_ino))
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                self._fsync_directory(directory)
                self._fsync_directory(self.uploads)
            except BaseException as original:
                try:
                    self._remove_local_storage(directory, directory_info, entries)
                except BaseException as cleanup_error:
                    raise cleanup_error from original
                raise
            with self.database.connect() as connection:
                commit_attempted = False
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    existing = connection.execute(
                        "SELECT * FROM snapshot_uploads WHERE device_id = ? AND idempotency_key_hash = ?",
                        (str(principal.device_id), idempotency_hash),
                    ).fetchone()
                    if existing is not None:
                        if (
                            existing["project_id"] != project_id
                            or existing["binding_id"] != binding_id
                            or not hmac.compare_digest(existing["manifest_json"], manifest_json)
                        ):
                            raise DistributedError("idempotency_conflict", "Upload idempotency key was already used for different content.", 409)
                        commit_attempted = True
                        connection.commit()
                        self._remove_local_storage(directory, directory_info, entries)
                        return self._upload_summary(existing, reused=True)
                    self._assert_storage_admission(connection, creating_upload=upload_id)
                    active = connection.execute(
                        "SELECT count(*) AS count, coalesce(sum(reserved_bytes), 0) AS bytes "
                        "FROM snapshot_uploads WHERE state IN ('receiving', 'committing') "
                        "AND deadline > ?",
                        (timestamp,),
                    ).fetchone()
                    retained = connection.execute(
                        "SELECT coalesce(sum(total_bytes), 0) AS bytes FROM immutable_snapshots "
                        "WHERE state = 'available'",
                    ).fetchone()["bytes"]
                    quarantined_uploads, quarantined_snapshots = self._quarantined_reservations(connection)
                    own_active = connection.execute(
                        "SELECT count(*) AS count FROM snapshot_uploads "
                        "WHERE device_id = ? AND state IN ('receiving', 'committing') AND deadline > ?",
                        (str(principal.device_id), timestamp),
                    ).fetchone()["count"]
                    if active["count"] >= self.limits.max_concurrent_uploads_total:
                        raise DistributedError("upload_capacity", "Snapshot upload capacity is full.", 429)
                    if own_active >= self.limits.max_concurrent_uploads_per_device:
                        raise DistributedError("upload_capacity", "Device upload capacity is full.", 429)
                    if active["bytes"] + quarantined_uploads + total > self.limits.max_temporary_bytes:
                        raise DistributedError("temporary_storage_full", "Temporary snapshot storage quota is full.", 413)
                    if (
                        retained + quarantined_snapshots + active["bytes"] + quarantined_uploads + total
                        > self.limits.max_storage_bytes
                    ):
                        raise DistributedError("snapshot_storage_full", "Snapshot retention storage quota is full.", 413)
                    connection.execute(
                        "INSERT INTO snapshot_uploads(upload_id, project_id, device_id, binding_id, "
                        "idempotency_key_hash, state, manifest_json, reserved_bytes, created_at, deadline) "
                        "VALUES (?, ?, ?, ?, ?, 'receiving', ?, ?, ?, ?)",
                        (
                            upload_id, project_id, str(principal.device_id), binding_id,
                            idempotency_hash, manifest_json,
                            total, timestamp, timestamp + self.limits.upload_deadline_seconds,
                        ),
                    )
                    self._record_storage_entries(
                        connection, "upload", upload_id, directory_info, entries,
                    )
                    commit_attempted = True
                    connection.commit()
                except BaseException as original:
                    if connection.in_transaction:
                        connection.rollback()
                    if not commit_attempted:
                        try:
                            self._remove_local_storage(directory, directory_info, entries)
                        except BaseException as cleanup_error:
                            raise cleanup_error from original
                    raise
        return {
            "upload_id": upload_id,
            "state": "receiving",
            "chunk_bytes": self.limits.max_chunk_bytes,
            "deadline": timestamp + self.limits.upload_deadline_seconds,
            "files": len(files),
            "total_bytes": total,
            "reused": False,
        }

    def accept_chunk(
        self,
        principal: DevicePrincipal,
        upload_id: str,
        file_index: int,
        chunk_index: int,
        body: bytes,
        now: int | None = None,
    ) -> dict[str, object]:
        timestamp = int(time.time()) if now is None else now
        _require_id(upload_id)
        if (
            type(file_index) is not int or file_index < 0
            or type(chunk_index) is not int or chunk_index < 0
            or not isinstance(body, bytes) or not 1 <= len(body) <= self.limits.max_chunk_bytes
        ):
            raise DistributedError("chunk_invalid", "Snapshot chunk is outside supported bounds.", 422)
        with self._lock, self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                upload = self._authorized_upload(connection, principal, upload_id, timestamp)
                files = json.loads(upload["manifest_json"])["files"]
                if file_index >= len(files):
                    raise DistributedError("chunk_invalid", "Snapshot file index is invalid.", 422)
                entry = files[file_index]
                chunk_count = (entry["size_bytes"] + self.limits.max_chunk_bytes - 1) // self.limits.max_chunk_bytes
                expected_size = min(
                    self.limits.max_chunk_bytes,
                    entry["size_bytes"] - chunk_index * self.limits.max_chunk_bytes,
                )
                if chunk_index >= chunk_count or len(body) != expected_size:
                    raise DistributedError("chunk_invalid", "Snapshot chunk length or index is invalid.", 422)
                digest = hashlib.sha256(body).hexdigest()
                existing = connection.execute(
                    "SELECT byte_length, sha256 FROM snapshot_upload_chunks "
                    "WHERE upload_id = ? AND file_index = ? AND chunk_index = ?",
                    (upload_id, file_index, chunk_index),
                ).fetchone()
                if existing is not None:
                    if existing["byte_length"] != len(body) or existing["sha256"] != digest:
                        raise DistributedError("chunk_conflict", "Chunk index was already submitted with different bytes.", 409)
                    connection.commit()
                    return {"accepted": True, "duplicate": True}
                previous = connection.execute(
                    "SELECT max(chunk_index) AS last FROM snapshot_upload_chunks "
                    "WHERE upload_id = ? AND file_index = ?",
                    (upload_id, file_index),
                ).fetchone()["last"]
                if chunk_index != (0 if previous is None else previous + 1):
                    raise DistributedError("chunk_out_of_order", "Snapshot chunks must be submitted in order.", 409)
                path = self.uploads / upload_id / f"file-{file_index:04d}.part"
                _, entries = self._owned_storage_entries(connection, "upload", upload_id, path.parent)
                identity = entries.get(path.name)
                if identity is None:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot upload file is unowned.", 409,
                    )
                self._write_chunk(path, body, chunk_index * self.limits.max_chunk_bytes, identity)
                connection.execute(
                    "INSERT INTO snapshot_upload_chunks"
                    "(upload_id, file_index, chunk_index, byte_length, sha256) VALUES (?, ?, ?, ?, ?)",
                    (upload_id, file_index, chunk_index, len(body), digest),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return {"accepted": True, "duplicate": False}

    def commit(
        self,
        principal: DevicePrincipal,
        upload_id: str,
        now: int | None = None,
    ) -> dict[str, object]:
        timestamp = int(time.time()) if now is None else now
        _require_id(upload_id)
        with self._lock, self._view_lifecycle_lock():
            with self.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    existing = connection.execute(
                        "SELECT * FROM snapshot_uploads WHERE upload_id = ? AND device_id = ?",
                        (upload_id, str(principal.device_id)),
                    ).fetchone()
                    if existing is not None and existing["state"] == "committed":
                        connection.commit()
                        self._remove_committed_upload(existing)
                        return self.snapshot_status(
                            existing["project_id"], existing["snapshot_id"], now=timestamp,
                        )
                    self._assert_storage_admission(connection)
                    upload = self._authorized_upload(connection, principal, upload_id, timestamp)
                    files = json.loads(upload["manifest_json"])["files"]
                    directory = self.uploads / upload_id
                    self._check_expected_tree(
                        directory, {f"file-{index:04d}.part" for index in range(len(files))},
                        set(), require_all=True, view=False,
                    )
                    _, upload_entries = self._owned_storage_entries(
                        connection, "upload", upload_id, directory,
                    )
                    source_files: list[tuple[dict[str, object], bytes]] = []
                    for index, entry in enumerate(files):
                        path = directory / f"file-{index:04d}.part"
                        identity = upload_entries[path.name]
                        data = self._read_private_file(
                            path, self.limits.max_file_bytes, identity=identity[1:],
                        )
                        if len(data) != entry["size_bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
                            raise DistributedError("snapshot_integrity_error", "Uploaded source does not match its declared content digest.", 422)
                        if b"\x00" in data:
                            raise DistributedError("snapshot_file_type_unsupported", "Only UTF-8 text source files are accepted.", 422)
                        try:
                            data.decode("utf-8", errors="strict")
                        except UnicodeDecodeError as exc:
                            raise DistributedError("snapshot_file_type_unsupported", "Only UTF-8 text source files are accepted.", 422) from exc
                        chunk_count = (len(data) + self.limits.max_chunk_bytes - 1) // self.limits.max_chunk_bytes
                        count = connection.execute(
                            "SELECT count(*) AS count FROM snapshot_upload_chunks "
                            "WHERE upload_id = ? AND file_index = ?",
                            (upload_id, index),
                        ).fetchone()["count"]
                        if count != chunk_count:
                            raise DistributedError("snapshot_incomplete", "Snapshot upload is incomplete.", 409)
                        source_files.append((entry, data))
                    temporary = connection.execute(
                        "SELECT coalesce(sum(reserved_bytes), 0) AS bytes FROM snapshot_uploads "
                        "WHERE state IN ('receiving', 'committing') AND deadline > ?",
                        (timestamp,),
                    ).fetchone()["bytes"]
                    quarantined_uploads, quarantined_snapshots = self._quarantined_reservations(connection)
                    temporary += quarantined_uploads
                    if temporary + upload["reserved_bytes"] > self.limits.max_temporary_bytes:
                        raise DistributedError("temporary_storage_full", "Snapshot commit would exceed temporary storage quota.", 413)
                    retained = connection.execute(
                        "SELECT coalesce(sum(total_bytes), 0) AS bytes FROM immutable_snapshots "
                        "WHERE state = 'available'",
                    ).fetchone()["bytes"]
                    if (
                        retained + quarantined_snapshots + temporary + upload["reserved_bytes"]
                        > self.limits.max_storage_bytes
                    ):
                        raise DistributedError("snapshot_storage_full", "Snapshot commit would exceed storage quota.", 413)
                    snapshot_id = os.urandom(16).hex()
                    key_fingerprint = connection.execute(
                        "SELECT key_fingerprint FROM paired_devices WHERE device_id = ?",
                        (str(principal.device_id),),
                    ).fetchone()["key_fingerprint"]
                    manifest = {
                        "schema_version": 1,
                        "project_id": upload["project_id"],
                        "source_device_id": upload["device_id"],
                        "workspace_binding_id": upload["binding_id"],
                        "snapshot_id": snapshot_id,
                        "created_at": timestamp,
                        "files": files,
                        "total_bytes": upload["reserved_bytes"],
                        "source": {
                            "kind": "paired_device",
                            "key_fingerprint": key_fingerprint,
                            "protocol_version": principal.protocol_version,
                        },
                    }
                    manifest_bytes = canonical_json(manifest)
                    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
                    staging = self.snapshots / f".{snapshot_id}.tmp"
                    final_dir = self.snapshots / snapshot_id
                    if self._entry_info(final_dir) is not None:
                        raise DistributedError(
                            "snapshot_storage_recovery_required",
                            "Snapshot destination already exists.",
                            409,
                        )
                    try:
                        staging.mkdir(mode=0o700)
                    except FileExistsError as exc:
                        raise DistributedError(
                            "snapshot_storage_recovery_required",
                            "Snapshot staging already exists.",
                            409,
                        ) from exc
                    staging_info = staging.lstat()
                    staging_identity = (staging_info.st_dev, staging_info.st_ino)
                    staging_entries: dict[str, tuple[str, str, str]] = {}
                    published = False
                    commit_attempted = False
                    try:
                        self._write_snapshot_tree(staging, source_files, manifest_bytes, staging_entries)
                        current = self._entry_info(staging)
                        if current is None or (
                            current.st_dev, current.st_ino,
                        ) != staging_identity:
                            raise DistributedError(
                                "snapshot_storage_recovery_required",
                                "Snapshot staging ownership changed before publication.",
                                409,
                            )
                        self._check_recorded_tree(staging, staging_entries, view=False)
                        self._seal_owned_directory(staging, staging_info, staging_entries, view=False)
                        if self._entry_info(final_dir) is not None:
                            raise DistributedError(
                                "snapshot_storage_recovery_required",
                                "Snapshot destination appeared during publication.",
                                409,
                            )
                        self._publish_directory(staging, final_dir, view=False)
                        published = True
                        current = self._entry_info(final_dir)
                        if current is None or (
                            current.st_dev, current.st_ino,
                        ) != staging_identity:
                            raise DistributedError(
                                "snapshot_storage_recovery_required",
                                "Snapshot staging ownership changed during publication.",
                                409,
                            )
                        self._fsync_directory(self.snapshots)
                        connection.execute(
                            "INSERT INTO immutable_snapshots(snapshot_id, schema_version, project_id, "
                            "device_id, binding_id, manifest_json, manifest_digest, total_bytes, "
                            "state, created_at, expires_at) VALUES (?, 1, ?, ?, ?, ?, ?, ?, "
                            "'available', ?, ?)",
                            (
                                snapshot_id, upload["project_id"], upload["device_id"],
                                upload["binding_id"], manifest_bytes.decode("utf-8"), manifest_digest,
                                upload["reserved_bytes"], timestamp,
                                timestamp + self.limits.retention_seconds,
                            ),
                        )
                        append_project_activity(
                            connection, upload["project_id"], "snapshot_committed",
                            {
                                "snapshot_id": snapshot_id,
                                "device_id": upload["device_id"],
                                "created_at": timestamp,
                                "total_bytes": upload["reserved_bytes"],
                            },
                            timestamp,
                        )
                        connection.execute(
                            "UPDATE snapshot_uploads SET state = 'committed', snapshot_id = ? "
                            "WHERE upload_id = ? AND state = 'receiving'",
                            (snapshot_id, upload_id),
                        )
                        connection.execute(
                            "DELETE FROM snapshot_upload_chunks WHERE upload_id = ?", (upload_id,),
                        )
                        self._record_storage_entries(
                            connection, "snapshot", snapshot_id, staging_info, staging_entries,
                        )
                        commit_attempted = True
                        connection.commit()
                    except BaseException as original:
                        if connection.in_transaction:
                            connection.rollback()
                        if commit_attempted:
                            raise
                        target = final_dir if published else staging
                        info = self._entry_info(target)
                        if info is not None:
                            if (info.st_dev, info.st_ino) != staging_identity:
                                raise DistributedError(
                                    "snapshot_storage_recovery_required",
                                    "Snapshot staging ownership changed during cleanup.",
                                    409,
                                ) from original
                            self._remove_local_storage(target, staging_info, staging_entries)
                        raise
                except BaseException:
                    if connection.in_transaction:
                        connection.rollback()
                    raise
            self._remove_committed_upload(upload)
        return self.snapshot_status(upload["project_id"], snapshot_id, now=timestamp)

    def snapshot_status(
        self,
        project_id: str,
        snapshot_id: str,
        now: int | None = None,
    ) -> dict[str, object]:
        _require_id(snapshot_id)
        timestamp = int(time.time()) if now is None else now
        with self.database.connect() as connection:
            return self._snapshot_status(connection, project_id, snapshot_id, timestamp)

    @staticmethod
    def _snapshot_status(
        connection: sqlite3.Connection, project_id: str, snapshot_id: str, timestamp: int,
    ) -> dict[str, object]:
        row = connection.execute(
            "SELECT s.snapshot_id, s.project_id, s.device_id, s.binding_id, s.manifest_json, "
            "s.manifest_digest, s.total_bytes, s.state, s.created_at, s.expires_at, "
            "EXISTS (SELECT 1 FROM distributed_tasks t WHERE t.snapshot_id = s.snapshot_id "
            "AND t.state IN ('queued', 'claimed')) AS active_reference "
            "FROM immutable_snapshots s WHERE s.snapshot_id = ? AND s.project_id = ?",
            (snapshot_id, project_id),
        ).fetchone()
        if row is None:
            raise DistributedError("snapshot_not_found", "Snapshot was not found for this project.", 404)
        if row["state"] != "available" or (
            row["expires_at"] <= timestamp and not row["active_reference"]
        ):
            raise DistributedError("snapshot_expired", "Snapshot is expired or unavailable.", 410)
        return {
            "snapshot_id": row["snapshot_id"],
            "project_id": row["project_id"],
            "source_device_id": row["device_id"],
            "workspace_binding_id": row["binding_id"],
            "state": "available",
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "total_bytes": row["total_bytes"],
            "manifest_digest": row["manifest_digest"],
            "manifest": json.loads(row["manifest_json"]),
        }

    def upload_status(
        self,
        principal: DevicePrincipal,
        upload_id: str,
        now: int | None = None,
    ) -> dict[str, object]:
        timestamp = int(time.time()) if now is None else now
        _require_id(upload_id)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM snapshot_uploads WHERE upload_id = ? AND device_id = ?",
                (upload_id, str(principal.device_id)),
            ).fetchone()
        if row is None:
            raise DistributedError("upload_not_found", "Snapshot upload was not found.", 404)
        if row["state"] == "expired" or row["deadline"] <= timestamp and row["state"] != "committed":
            raise DistributedError("upload_expired", "Snapshot upload deadline has passed.", 410)
        data = json.loads(row["manifest_json"])
        return {
            "upload_id": row["upload_id"],
            "state": row["state"],
            "deadline": row["deadline"],
            "files": len(data["files"]),
            "total_bytes": row["reserved_bytes"],
            "snapshot_id": row["snapshot_id"],
        }

    def list_snapshots(self, project_id: str, now: int | None = None) -> tuple[dict[str, object], ...]:
        timestamp = int(time.time()) if now is None else now
        with self.database.connect() as connection:
            ids = connection.execute(
                "SELECT s.snapshot_id FROM immutable_snapshots s "
                "WHERE s.project_id = ? AND s.state = 'available' "
                "AND (s.expires_at > ? OR EXISTS ("
                "SELECT 1 FROM distributed_tasks t WHERE t.snapshot_id = s.snapshot_id "
                "AND t.state IN ('queued', 'claimed'))) "
                "ORDER BY s.created_at DESC, s.snapshot_id DESC LIMIT 256",
                (project_id, timestamp),
            ).fetchall()
        return tuple(
            self.snapshot_status(project_id, row["snapshot_id"], timestamp)
            for row in ids
        )

    def expire(self, now: int | None = None) -> int:
        timestamp = int(time.time()) if now is None else now
        with self._lock, self._view_lifecycle_lock():
            with self.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    expired_snapshots = connection.execute(
                        "SELECT snapshot_id, project_id, expires_at FROM immutable_snapshots "
                        "WHERE state = 'available' AND expires_at <= ? AND NOT EXISTS "
                        "(SELECT 1 FROM distributed_tasks t WHERE t.snapshot_id = immutable_snapshots.snapshot_id "
                        "AND t.state IN ('queued', 'claimed')) ORDER BY project_id, snapshot_id",
                        (timestamp,),
                    ).fetchall()
                    connection.execute(
                        "UPDATE snapshot_uploads SET state = 'expired' "
                        "WHERE state IN ('receiving', 'committing') AND deadline <= ?",
                        (timestamp,),
                    )
                    connection.execute(
                        "UPDATE immutable_snapshots SET state = 'expired' WHERE state = 'available' "
                        "AND expires_at <= ? AND NOT EXISTS (SELECT 1 FROM distributed_tasks t "
                        "WHERE t.snapshot_id = immutable_snapshots.snapshot_id "
                        "AND t.state IN ('queued', 'claimed'))",
                        (timestamp,),
                    )
                    for snapshot in expired_snapshots:
                        append_project_activity(
                            connection, snapshot["project_id"], "snapshot_expired",
                            {
                                "snapshot_id": snapshot["snapshot_id"],
                                "expired_at": timestamp,
                                "retention_deadline": snapshot["expires_at"],
                            },
                            timestamp,
                        )
                    connection.commit()
                    expired = connection.execute(
                        "SELECT upload_id, manifest_json, reserved_bytes FROM snapshot_uploads "
                        "WHERE state = 'expired' AND deadline <= ?",
                        (timestamp,),
                    ).fetchall()
                    snapshots = connection.execute(
                        "SELECT snapshot_id, manifest_json, manifest_digest FROM immutable_snapshots "
                        "WHERE state = 'expired'",
                    ).fetchall()
                except BaseException:
                    if connection.in_transaction:
                        connection.rollback()
                    raise
                removed = 0
                for row in snapshots:
                    try:
                        connection.execute("BEGIN IMMEDIATE")
                        self._recover_view_staging(connection, snapshot_id=row["snapshot_id"])
                        self._remove_expired_source_view(connection, row)
                        connection.commit()
                        self._remove_expired_snapshot(connection, row)
                        removed += 1
                    except DistributedError as exc:
                        if connection.in_transaction:
                            connection.rollback()
                        _logger.warning(
                            "Expired snapshot %r retained for review (%s).",
                            row["snapshot_id"], exc.code,
                        )
                for row in expired:
                    try:
                        self._remove_expired_upload(connection, row)
                        removed += 1
                    except DistributedError as exc:
                        _logger.warning(
                            "Expired snapshot upload %r retained for review (%s).",
                            row["upload_id"], exc.code,
                        )
        return removed

    def cleanup(self, now: int | None = None) -> int:
        removed = self.expire(now)
        with self._lock, self._view_lifecycle_lock(), self.database.connect() as connection:
            pending = connection.execute(
                "SELECT snapshot_id FROM snapshot_view_staging ORDER BY snapshot_id",
            ).fetchall()
            for row in pending:
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    self._recover_view_staging(connection, snapshot_id=row["snapshot_id"])
                    connection.commit()
                except DistributedError as exc:
                    if connection.in_transaction:
                        connection.rollback()
                    _logger.warning(
                        "Snapshot source view %r retained for review (%s).",
                        row["snapshot_id"], exc.code,
                    )
                except BaseException:
                    if connection.in_transaction:
                        connection.rollback()
                    raise
            committed_uploads = connection.execute(
                "SELECT upload_id, manifest_json, reserved_bytes FROM snapshot_uploads "
                "WHERE state = 'committed'",
            ).fetchall()
            for row in committed_uploads:
                try:
                    self._remove_committed_upload(row)
                except DistributedError as exc:
                    _logger.warning(
                        "Committed snapshot upload %r retained for review (%s).",
                        row["upload_id"], exc.code,
                    )
            self._remove_orphan_upload_dirs()
            self._remove_orphaned_snapshot_dirs()
        return removed

    def _upload_summary(self, row: sqlite3.Row, *, reused: bool) -> dict[str, object]:
        return {
            "upload_id": row["upload_id"],
            "state": row["state"],
            "chunk_bytes": self.limits.max_chunk_bytes,
            "deadline": row["deadline"],
            "files": len(json.loads(row["manifest_json"])["files"]),
            "total_bytes": row["reserved_bytes"],
            "reused": reused,
        }

    def open_source(
        self, project_id: str, snapshot_id: str, now: int | None = None, *,
        cancellation: threading.Event | None = None,
    ) -> SnapshotSource:
        if cancellation and cancellation.is_set():
            raise InterruptedError("Snapshot source capture cancelled")
        return SnapshotSource(
            self, self.snapshot_status(project_id, snapshot_id, now), cancellation=cancellation,
        )

    def _validate_client_manifest(self, value: object) -> tuple[list[dict[str, object]], int]:
        if not isinstance(value, list) or not 1 <= len(value) <= self.limits.max_files:
            raise DistributedError("snapshot_manifest_invalid", "Snapshot file list is outside supported bounds.", 422)
        result: list[dict[str, object]] = []
        seen: set[str] = set()
        total = 0
        for entry in value:
            if not isinstance(entry, dict) or set(entry) != {"path", "file_type", "size_bytes", "sha256"}:
                raise DistributedError("snapshot_manifest_invalid", "Snapshot file metadata is invalid.", 422)
            path = entry["path"]
            self._validate_path(path)
            canonical = unicodedata.normalize("NFC", path).casefold()
            if canonical in seen:
                raise DistributedError("snapshot_path_collision", "Snapshot contains duplicate or platform-colliding paths.", 422)
            seen.add(canonical)
            components = PurePosixPath(path).parts
            excluded_directories = {
                ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules",
                "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
                ".nox", ".cache", "dist", "build", "htmlcov", "coverage",
                "site-packages", ".ssh", ".aws",
            }
            filename = PurePosixPath(path).name.lower()
            excluded_names = {
                ".env", ".npmrc", ".pypirc", ".netrc", ".git-credentials",
                "id_rsa", "id_ed25519", "credentials", "secrets",
            }
            suffix_lower = PurePosixPath(path).suffix.lower()
            if (
                any(part in excluded_directories for part in components[:-1])
                or filename in excluded_names
                or filename.startswith(".env.") and filename not in {
                    ".env.example", ".env.sample", ".env.template",
                }
                or suffix_lower in {".pem", ".key", ".p12", ".pfx", ".crt", ".cer", ".der"}
            ):
                raise DistributedError("snapshot_path_excluded", "Snapshot path matches a protected exclusion rule.", 422)
            if entry["file_type"] != "regular":
                raise DistributedError("snapshot_file_type_unsupported", "Only regular files are accepted.", 422)
            suffix = PurePosixPath(path).suffix.lower()
            supported = {
                ".py", ".pyi", ".md", ".rst", ".txt", ".toml", ".ini", ".cfg",
                ".yaml", ".yml", ".json", ".xml", ".html", ".css", ".js", ".jsx",
                ".ts", ".tsx", ".sh", ".sql", ".go", ".rs", ".java", ".c", ".h",
                ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".lua",
            }
            if suffix not in supported and PurePosixPath(path).name not in {
                "Dockerfile", "Makefile", "GNUmakefile", "Justfile", "Procfile",
                ".gitignore", ".dockerignore", ".editorconfig", ".coveragerc",
                ".env.example", ".env.sample", ".env.template",
            }:
                raise DistributedError("snapshot_file_type_unsupported", "Snapshot file extension is unsupported.", 422)
            size = entry["size_bytes"]
            digest = entry["sha256"]
            if type(size) is not int or not 0 <= size <= self.limits.max_file_bytes:
                raise DistributedError("snapshot_file_too_large", "Snapshot file size is outside supported bounds.", 413)
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise DistributedError("snapshot_manifest_invalid", "Snapshot file digest is invalid.", 422)
            total += size
            if total > self.limits.max_total_bytes:
                raise DistributedError("snapshot_too_large", "Total snapshot size exceeds the configured limit.", 413)
            result.append({"path": path, "file_type": "regular", "size_bytes": size, "sha256": digest})
        return result, total

    def _validate_path(self, path: object) -> None:
        if not isinstance(path, str):
            raise DistributedError("snapshot_path_invalid", "Snapshot path is invalid.", 422)
        try:
            byte_length = len(path.encode("utf-8", errors="strict"))
        except UnicodeEncodeError as exc:
            raise DistributedError("snapshot_path_invalid", "Snapshot path is invalid.", 422) from exc
        if (
            not path or len(path) > self.limits.max_path_length
            or "\\" in path or "\x00" in path or any(ord(c) < 32 or ord(c) == 127 for c in path)
            or byte_length > self.limits.max_path_length
        ):
            raise DistributedError("snapshot_path_invalid", "Snapshot path is invalid.", 422)
        parsed = PurePosixPath(path)
        windows_reserved = {
            "CON", "PRN", "AUX", "NUL", *(f"COM{number}" for number in range(1, 10)),
            *(f"LPT{number}" for number in range(1, 10)),
        }
        if (
            parsed.is_absolute() or parsed.as_posix() != path
            or any(part in {"", ".", ".."} for part in parsed.parts)
            or len(parsed.parts) > self.limits.max_path_depth
            or path.startswith("//")
            or re.match(r"^[A-Za-z]:", path) is not None
            or any(
                ":" in part or part.endswith((".", " "))
                or part.split(".", 1)[0].upper() in windows_reserved
                for part in parsed.parts
            )
        ):
            raise DistributedError("snapshot_path_invalid", "Snapshot path must be safe and workspace-relative.", 422)

    def _authorized_upload(
        self,
        connection: sqlite3.Connection,
        principal: DevicePrincipal,
        upload_id: str,
        timestamp: int,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM snapshot_uploads WHERE upload_id = ? AND device_id = ?",
            (upload_id, str(principal.device_id)),
        ).fetchone()
        if row is None:
            raise DistributedError("upload_not_found", "Snapshot upload was not found.", 404)
        if row["state"] != "receiving":
            raise DistributedError("upload_state_invalid", "Snapshot upload is not accepting data.", 409)
        if row["deadline"] <= timestamp:
            raise DistributedError("upload_expired", "Snapshot upload deadline has passed.", 410)
        self.registry.require_binding(row["project_id"], row["device_id"], row["binding_id"], timestamp)
        return row

    @staticmethod
    def _write_chunk(
        path: Path, data: bytes, offset: int, identity: tuple[str, str, str],
    ) -> None:
        flags = os.O_WRONLY | os.O_CLOEXEC | os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError as exc:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot upload file is missing.", 409,
            ) from exc
        try:
            info = os.fstat(descriptor)
            if (
                identity != ("file", str(info.st_dev), str(info.st_ino))
                or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1
            ):
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot upload file changed.", 409,
                )
            position = offset
            view = memoryview(data)
            while view:
                written = os.pwrite(descriptor, view, position)
                if written <= 0:
                    raise OSError("Snapshot chunk write made no progress")
                position += written
                view = view[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _read_private_file(
        path: Path, maximum: int, *, identity: tuple[str, str] | None = None,
    ) -> bytes:
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if identity is not None and (str(info.st_dev), str(info.st_ino)) != identity:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot storage file changed.", 409,
                )
            if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
                raise DistributedError("snapshot_integrity_error", "Temporary snapshot object is invalid.", 422)
            pieces: list[bytes] = []
            remaining = maximum + 1
            while remaining:
                chunk = os.read(descriptor, min(64 * 1024, remaining))
                if not chunk:
                    break
                pieces.append(chunk)
                remaining -= len(chunk)
            data = b"".join(pieces)
            if len(data) > maximum:
                raise DistributedError("snapshot_integrity_error", "Temporary snapshot object exceeds its bound.", 422)
            return data
        finally:
            os.close(descriptor)

    def _write_snapshot_tree(
        self,
        staging: Path,
        files: list[tuple[dict[str, object], bytes]],
        manifest: bytes,
        entries: dict[str, tuple[str, str, str]],
    ) -> None:
        objects = staging / "objects"
        objects.mkdir(mode=0o700)
        objects_info = objects.lstat()
        entries["objects"] = ("directory", str(objects_info.st_dev), str(objects_info.st_ino))
        for index, (_, data) in enumerate(files):
            path = objects / f"{index:04d}"
            descriptor = os.open(
                path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o400,
            )
            try:
                info = os.fstat(descriptor)
                entries[f"objects/{index:04d}"] = ("file", str(info.st_dev), str(info.st_ino))
                self._write_all(descriptor, data)
                os.fchmod(descriptor, 0o400)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        manifest_path = staging / "manifest.json"
        descriptor = os.open(
            manifest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o400,
        )
        try:
            info = os.fstat(descriptor)
            entries["manifest.json"] = ("file", str(info.st_dev), str(info.st_ino))
            self._write_all(descriptor, manifest)
            os.fchmod(descriptor, 0o400)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _materialize_view(
        self,
        snapshot_id: str,
        manifest: dict[str, Any],
        files: list[tuple[dict[str, object], bytes]],
        cancellation: threading.Event | None = None,
    ) -> None:
        view = self.views / snapshot_id
        digest = hashlib.sha256(canonical_json(manifest)).hexdigest()
        with self._view_lifecycle_lock(cancellation), self.database.connect() as connection:
            def check_current() -> None:
                current = self._snapshot_status(
                    connection, str(manifest["project_id"]), snapshot_id, int(time.time()),
                )
                if current["manifest_digest"] != digest:
                    raise DistributedError(
                        "snapshot_integrity_error", "Committed snapshot manifest changed.", 410,
                    )

            def check_after_publication() -> None:
                try:
                    check_current()
                except DistributedError as expired:
                    if expired.code != "snapshot_expired":
                        raise
                    try:
                        connection.execute("BEGIN IMMEDIATE")
                        snapshot = connection.execute(
                            "SELECT snapshot_id, manifest_json, manifest_digest "
                            "FROM immutable_snapshots WHERE snapshot_id = ? AND project_id = ?",
                            (snapshot_id, str(manifest["project_id"])),
                        ).fetchone()
                        if snapshot is not None:
                            self._remove_expired_source_view(connection, snapshot)
                        connection.commit()
                    except BaseException as cleanup_error:
                        if connection.in_transaction:
                            connection.rollback()
                        raise cleanup_error from expired
                    raise

            try:
                connection.execute("BEGIN IMMEDIATE")
                pending = connection.execute(
                    "SELECT 1 FROM snapshot_view_staging WHERE snapshot_id = ?", (snapshot_id,),
                ).fetchone()
                self._recover_view_staging(connection, snapshot_id=snapshot_id)
                connection.commit()
                if pending is not None:
                    check_after_publication()
                connection.execute("BEGIN IMMEDIATE")
                check_current()
                if self._entry_info(view) is not None:
                    verified = self._verify_source_view(view, manifest, cancellation)
                    current = self._entry_info(view)
                    if current is None or (
                        current.st_dev, current.st_ino,
                    ) != (verified.st_dev, verified.st_ino):
                        raise DistributedError(
                            "snapshot_integrity_error", "Committed source view changed.", 410,
                        )
                    connection.commit()
                    return
                connection.execute(
                    "DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,),
                )
                connection.execute(
                    "DELETE FROM snapshot_view_entries WHERE snapshot_id = ?", (snapshot_id,),
                )
                legacy_staging = self.views / f".{snapshot_id}.tmp"
                if self._entry_info(legacy_staging) is not None:
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Unowned source view staging requires operator review.",
                        409,
                    )
                token = os.urandom(16).hex()
                staging = self.views / f".{snapshot_id}.{token}.tmp"
                if self._entry_info(staging) is not None:
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view staging name is already in use.",
                        409,
                    )
                connection.execute(
                    "INSERT INTO snapshot_view_staging(snapshot_id, token, manifest_digest) "
                    "VALUES (?, ?, ?)",
                    (snapshot_id, token, digest),
                )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise

            staging_identity: tuple[int, int] | None = None
            commit_attempted = False
            try:
                connection.execute("BEGIN IMMEDIATE")
                record = connection.execute(
                    "SELECT token FROM snapshot_view_staging WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
                if record is None or record["token"] != token:
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view reservation changed before publication.",
                        409,
                    )
                check_current()
                if cancellation and cancellation.is_set():
                    raise InterruptedError("Snapshot source capture cancelled")
                try:
                    staging.mkdir(mode=0o700)
                except FileExistsError as exc:
                    connection.execute(
                        "DELETE FROM snapshot_view_staging WHERE snapshot_id = ? AND token = ?",
                        (snapshot_id, token),
                    )
                    connection.commit()
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view staging already exists and requires recovery.",
                        409,
                    ) from exc
                info = staging.lstat()
                staging_info = info
                staging_identity = (info.st_dev, info.st_ino)
                if (
                    not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise DistributedError(
                        "snapshot_view_recovery_required", "Source view staging is unsafe.", 409,
                    )
                connection.execute(
                    "UPDATE snapshot_view_staging SET staging_device = ?, staging_inode = ? "
                    "WHERE snapshot_id = ? AND token = ?",
                    (str(info.st_dev), str(info.st_ino), snapshot_id, token),
                )
                connection.commit()
                connection.execute("BEGIN IMMEDIATE")
                record = connection.execute(
                    "SELECT token, staging_device, staging_inode FROM snapshot_view_staging "
                    "WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchone()
                if (
                    record is None or record["token"] != token
                    or (record["staging_device"], record["staging_inode"])
                    != (str(info.st_dev), str(info.st_ino))
                ):
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view ownership changed before publication.",
                        409,
                    )
                check_current()
                created_directories: dict[str, tuple[int, int]] = {}

                def record_entry(path: Path, entry_info: os.stat_result, kind: str) -> None:
                    relative = path.relative_to(staging).as_posix()
                    connection.execute(
                        "INSERT INTO snapshot_view_entries(snapshot_id, path, kind, device, inode) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (snapshot_id, relative, kind, str(entry_info.st_dev), str(entry_info.st_ino)),
                    )
                    connection.commit()
                    connection.execute("BEGIN IMMEDIATE")
                    current = path.lstat()
                    if (current.st_dev, current.st_ino) != (entry_info.st_dev, entry_info.st_ino):
                        raise DistributedError(
                            "snapshot_view_recovery_required",
                            "Source view entry changed during creation.",
                            409,
                        )
                    check_current()

                for entry, data in files:
                    if cancellation and cancellation.is_set():
                        raise InterruptedError("Snapshot source capture cancelled")
                    components = PurePosixPath(str(entry["path"])).parts
                    parent = staging
                    for component in components[:-1]:
                        parent = parent / component
                        relative = parent.relative_to(staging).as_posix()
                        if relative not in created_directories:
                            try:
                                parent.mkdir(mode=0o700)
                            except FileExistsError as exc:
                                raise DistributedError(
                                    "snapshot_view_recovery_required",
                                    "Source view directory appeared during creation.",
                                    409,
                                ) from exc
                            info = parent.lstat()
                            if (
                                not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                                or info.st_mode & 0o077 or info.st_dev != staging_identity[0]
                            ):
                                raise DistributedError(
                                    "snapshot_view_recovery_required",
                                    "Source view contains an unsafe directory.",
                                    409,
                                )
                            record_entry(parent, info, "directory")
                            created_directories[relative] = (info.st_dev, info.st_ino)
                        else:
                            info = parent.lstat()
                            if (info.st_dev, info.st_ino) != created_directories[relative]:
                                raise DistributedError(
                                    "snapshot_view_recovery_required",
                                    "Source view directory changed during creation.",
                                    409,
                                )
                    target = parent / components[-1]
                    descriptor = os.open(
                        target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                        0o400,
                    )
                    try:
                        info = os.fstat(descriptor)
                        if (
                            not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                            or info.st_mode & 0o077 or info.st_nlink != 1
                            or info.st_dev != staging_identity[0]
                        ):
                            raise DistributedError(
                                "snapshot_view_recovery_required",
                                "Source view contains an unsafe file.",
                                409,
                            )
                        record_entry(target, info, "file")
                        self._write_all(descriptor, data)
                        os.fchmod(descriptor, 0o400)
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                if cancellation and cancellation.is_set():
                    raise InterruptedError("Snapshot source capture cancelled")
                check_current()
                entries = self._check_owned_view_entries(connection, snapshot_id, staging, manifest)
                self._verify_source_view(staging, manifest, cancellation)
                self._seal_owned_directory(staging, staging_info, entries, view=True)
                if self._entry_info(view) is not None:
                    raise DistributedError(
                        "snapshot_view_recovery_required", "Source view appeared during publication.", 409,
                    )
                self._publish_directory(staging, view, view=True)
                self._fsync_directory(self.views)
                check_current()
                if cancellation and cancellation.is_set():
                    raise InterruptedError("Snapshot source capture cancelled")
                self._record_source_view(connection, snapshot_id, digest, staging_identity)
                connection.execute(
                    "DELETE FROM snapshot_view_staging WHERE snapshot_id = ? AND token = ?",
                    (snapshot_id, token),
                )
                commit_attempted = True
                connection.commit()
                check_after_publication()
            except BaseException as original:
                if connection.in_transaction:
                    connection.rollback()
                if commit_attempted:
                    raise
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    self._recover_view_staging(
                        connection, snapshot_id=snapshot_id, token=token, discard=True,
                    )
                    connection.commit()
                except BaseException as cleanup_error:
                    if connection.in_transaction:
                        connection.rollback()
                    raise cleanup_error from original
                raise

    def _recover_view_staging(
        self, connection: sqlite3.Connection, *,
        snapshot_id: str | None = None, token: str | None = None, discard: bool = False,
    ) -> None:
        rows = connection.execute(
            "SELECT v.snapshot_id, v.token, v.manifest_digest AS staging_digest, "
            "v.staging_device, v.staging_inode, "
            "s.manifest_json, s.manifest_digest, s.state, s.expires_at, "
            "EXISTS (SELECT 1 FROM distributed_tasks t WHERE t.snapshot_id = v.snapshot_id "
            "AND t.state IN ('queued', 'claimed')) AS active_reference "
            "FROM snapshot_view_staging v "
            "LEFT JOIN immutable_snapshots s ON s.snapshot_id = v.snapshot_id "
            "WHERE (? IS NULL OR v.snapshot_id = ?) AND (? IS NULL OR v.token = ?) "
            "ORDER BY v.snapshot_id",
            (snapshot_id, snapshot_id, token, token),
        ).fetchall()
        for row in rows:
            stored_id, stored_token = row["snapshot_id"], row["token"]
            if (
                not isinstance(stored_id, str) or re.fullmatch(r"[0-9a-f]{32}", stored_id) is None
                or not isinstance(stored_token, str) or re.fullmatch(r"[0-9a-f]{32}", stored_token) is None
                or row["manifest_json"] is None
            ):
                raise DistributedError(
                    "snapshot_view_recovery_required", "Source view ownership record is invalid.", 409,
                )
            view = self.views / stored_id
            staging = self.views / f".{stored_id}.{stored_token}.tmp"
            try:
                manifest = json.loads(row["manifest_json"])
            except (TypeError, ValueError) as exc:
                raise DistributedError(
                    "snapshot_integrity_error", "Committed snapshot manifest is invalid.", 410,
                ) from exc
            digest = hashlib.sha256(canonical_json(manifest)).hexdigest()
            if digest != row["manifest_digest"] or digest != row["staging_digest"]:
                raise DistributedError(
                    "snapshot_integrity_error", "Committed snapshot manifest changed.", 410,
                )
            view_info = self._entry_info(view)
            staging_info = self._entry_info(staging)
            if view_info is not None and staging_info is not None:
                raise DistributedError(
                    "snapshot_view_recovery_required",
                    "Both source view and staging exist during recovery.",
                    409,
                )
            for info in (view_info, staging_info):
                if info is not None and (
                    not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or str(info.st_dev) != row["staging_device"]
                    or str(info.st_ino) != row["staging_inode"]
                ):
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view ownership cannot be verified.",
                        409,
                    )
            if view_info is not None:
                remove = discard or row["state"] != "available" or (
                    row["expires_at"] <= int(time.time()) and not row["active_reference"]
                )
                entries = self._check_owned_view_entries(
                    connection, stored_id, view, manifest, verify_content=remove,
                )
                if remove:
                    self._remove_owned_directory(view, view_info, entries, view=True)
                    self._fsync_directory(self.views)
                else:
                    self._verify_source_view(view, manifest)
                    self._record_source_view(
                        connection, stored_id, digest, (view_info.st_dev, view_info.st_ino),
                    )
            if staging_info is not None:
                entries = self._check_owned_view_entries(connection, stored_id, staging, manifest)
                self._remove_owned_directory(staging, staging_info, entries, view=True)
                self._fsync_directory(self.views)
            if view_info is None or remove:
                connection.execute(
                    "DELETE FROM snapshot_view_entries WHERE snapshot_id = ?", (stored_id,),
                )
            connection.execute(
                "DELETE FROM snapshot_view_staging WHERE snapshot_id = ? AND token = ?",
                (stored_id, stored_token),
            )

    @staticmethod
    def _record_source_view(
        connection: sqlite3.Connection, snapshot_id: str, digest: str, identity: tuple[int, int],
    ) -> None:
        expected = (digest, str(identity[0]), str(identity[1]))
        row = connection.execute(
            "SELECT manifest_digest, device, inode FROM snapshot_views WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        if row is not None:
            if (row["manifest_digest"], row["device"], row["inode"]) != expected:
                raise DistributedError(
                    "snapshot_view_recovery_required", "Source view ownership record changed.", 409,
                )
            return
        connection.execute(
            "INSERT INTO snapshot_views(snapshot_id, manifest_digest, device, inode) "
            "VALUES (?, ?, ?, ?)",
            (snapshot_id, *expected),
        )

    def _remove_expired_source_view(
        self, connection: sqlite3.Connection, snapshot: sqlite3.Row,
    ) -> None:
        snapshot_id = self._storage_id(snapshot["snapshot_id"])
        row = connection.execute(
            "SELECT manifest_digest, device, inode FROM snapshot_views WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        view = self.views / snapshot_id
        info = self._entry_info(view)
        if info is None:
            if row is not None:
                connection.execute("DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,))
            connection.execute(
                "DELETE FROM snapshot_view_entries WHERE snapshot_id = ?", (snapshot_id,),
            )
            return
        if row is None or (
            not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or str(info.st_dev) != row["device"] or str(info.st_ino) != row["inode"]
            or row["manifest_digest"] != snapshot["manifest_digest"]
        ):
            raise DistributedError(
                "snapshot_view_recovery_required", "Expired source view ownership is unverified.", 409,
            )
        try:
            manifest = json.loads(snapshot["manifest_json"])
        except (TypeError, ValueError) as exc:
            raise DistributedError(
                "snapshot_integrity_error", "Committed snapshot manifest is invalid.", 410,
            ) from exc
        if hashlib.sha256(canonical_json(manifest)).hexdigest() != row["manifest_digest"]:
            raise DistributedError(
                "snapshot_integrity_error", "Committed snapshot manifest changed.", 410,
            )
        entries = self._check_owned_view_entries(
            connection, snapshot_id, view, manifest, verify_content=True,
        )
        current = self._entry_info(view)
        if current is None or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise DistributedError(
                "snapshot_view_recovery_required", "Expired source view changed during cleanup.", 409,
            )
        self._remove_owned_directory(view, info, entries, view=True)
        self._fsync_directory(self.views)
        connection.execute("DELETE FROM snapshot_views WHERE snapshot_id = ?", (snapshot_id,))
        connection.execute("DELETE FROM snapshot_view_entries WHERE snapshot_id = ?", (snapshot_id,))

    @staticmethod
    def _record_storage_entries(
        connection: sqlite3.Connection, owner_type: str, owner_id: str,
        root_info: os.stat_result, entries: dict[str, tuple[str, str, str]],
    ) -> None:
        rows = [("", "directory", str(root_info.st_dev), str(root_info.st_ino))]
        rows.extend((path, *identity) for path, identity in entries.items())
        connection.executemany(
            "INSERT INTO snapshot_storage_entries(owner_type, owner_id, path, kind, device, inode) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(owner_type, owner_id, *row) for row in rows],
        )

    @staticmethod
    def _storage_id(value: object) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot storage identifier is invalid.", 409,
            )
        return value

    def _assert_storage_admission(
        self, connection: sqlite3.Connection, *, creating_upload: str | None = None,
    ) -> None:
        uploads = {
            self._storage_id(row["upload_id"])
            for row in connection.execute("SELECT upload_id FROM snapshot_uploads")
        }
        snapshots = {
            self._storage_id(row["snapshot_id"])
            for row in connection.execute("SELECT snapshot_id FROM immutable_snapshots")
        }
        if creating_upload is not None:
            uploads.add(self._storage_id(creating_upload))
        if any(path.name not in uploads for path in self.uploads.iterdir()) or any(
            path.name not in snapshots for path in self.snapshots.iterdir()
        ):
            raise DistributedError(
                "snapshot_storage_recovery_required",
                "Unowned snapshot storage must be reviewed before admitting new data.",
                409,
            )

    def _quarantined_reservations(self, connection: sqlite3.Connection) -> tuple[int, int]:
        uploads = 0
        for row in connection.execute(
            "SELECT upload_id, reserved_bytes FROM snapshot_uploads "
            "WHERE state IN ('expired', 'committed')",
        ):
            upload_id = self._storage_id(row["upload_id"])
            if self._entry_info(self.uploads / upload_id) is not None:
                if type(row["reserved_bytes"]) is not int or row["reserved_bytes"] < 0:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot reservation is invalid.", 409,
                    )
                uploads += row["reserved_bytes"]
        snapshots = 0
        for row in connection.execute(
            "SELECT snapshot_id, total_bytes FROM immutable_snapshots WHERE state = 'expired'",
        ):
            snapshot_id = self._storage_id(row["snapshot_id"])
            if self._entry_info(self.snapshots / snapshot_id) is not None:
                if type(row["total_bytes"]) is not int or row["total_bytes"] < 0:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot reservation is invalid.", 409,
                    )
                snapshots += row["total_bytes"]
        return uploads, snapshots

    def _owned_storage_entries(
        self, connection: sqlite3.Connection, owner_type: str, owner_id: str, root: Path,
    ) -> tuple[os.stat_result, dict[str, tuple[str, str, str]]]:
        rows = {
            row["path"]: (row["kind"], row["device"], row["inode"])
            for row in connection.execute(
                "SELECT path, kind, device, inode FROM snapshot_storage_entries "
                "WHERE owner_type = ? AND owner_id = ?",
                (owner_type, owner_id),
            )
        }
        info = root.lstat()
        if (
            rows.pop("", None) != ("directory", str(info.st_dev), str(info.st_ino))
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise DistributedError(
                "snapshot_storage_recovery_required",
                "Snapshot directory ownership cannot be verified.",
                409,
            )
        self._check_recorded_tree(root, rows, view=False)
        return info, rows

    def _remove_local_storage(
        self, root: Path, identity: os.stat_result, entries: dict[str, tuple[str, str, str]],
    ) -> None:
        current = self._entry_info(root)
        if current is None:
            return
        if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot directory ownership changed.", 409,
            )
        self._check_recorded_tree(root, entries, view=False)
        self._remove_owned_directory(root, identity, entries, view=False)
        self._fsync_directory(root.parent)

    def _cleanup_manifest(self, value: str) -> tuple[dict[str, Any], list[dict[str, object]]]:
        try:
            manifest = json.loads(value)
            if not isinstance(manifest, dict):
                raise ValueError("Invalid snapshot manifest")
            files, total = self._validate_client_manifest(manifest["files"])
            if manifest.get("total_bytes") != total:
                raise ValueError("Invalid snapshot byte count")
            return manifest, files
        except (DistributedError, KeyError, TypeError, ValueError) as exc:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot storage metadata is invalid.", 409,
            ) from exc

    def _remove_expired_upload(
        self, connection: sqlite3.Connection, upload: sqlite3.Row,
    ) -> None:
        upload_id = self._storage_id(upload["upload_id"])
        directory = self.uploads / upload_id
        if self._entry_info(directory) is None:
            connection.execute(
                "DELETE FROM snapshot_storage_entries WHERE owner_type = 'upload' AND owner_id = ?",
                (upload_id,),
            )
            return
        manifest, files = self._cleanup_manifest(upload["manifest_json"])
        if manifest["total_bytes"] != upload["reserved_bytes"]:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot upload reservation changed.", 409,
            )
        names = {f"file-{index:04d}.part" for index in range(len(files))}
        self._check_expected_tree(directory, names, set(), require_all=False, view=False)
        info, entries = self._owned_storage_entries(connection, "upload", upload_id, directory)
        chunks: dict[int, list[sqlite3.Row]] = {index: [] for index in range(len(files))}
        for chunk in connection.execute(
            "SELECT file_index, chunk_index, byte_length, sha256 FROM snapshot_upload_chunks "
            "WHERE upload_id = ? ORDER BY file_index, chunk_index",
            (upload["upload_id"],),
        ):
            if chunk["file_index"] not in chunks:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot upload chunks are invalid.", 409,
                )
            chunks[chunk["file_index"]].append(chunk)
        for index, entry in enumerate(files):
            records = chunks[index]
            declared_size = entry["size_bytes"]
            if type(declared_size) is not int or any(
                record["chunk_index"] != position or type(record["byte_length"]) is not int
                or record["byte_length"] <= 0
                for position, record in enumerate(records)
            ):
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot upload chunks are invalid.", 409,
                )
            size = sum(record["byte_length"] for record in records)
            if size > declared_size:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot upload chunks are invalid.", 409,
                )
            name = f"file-{index:04d}.part"
            if self._entry_info(directory / name) is None:
                continue
            data = self._read_cleanup_file(directory / name, size, identity=entries[name])
            offset = 0
            for record in records:
                end = offset + record["byte_length"]
                if hashlib.sha256(data[offset:end]).hexdigest() != record["sha256"]:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot upload content changed.", 409,
                    )
                offset = end
        self._remove_owned_directory(directory, info, entries, view=False)
        self._fsync_directory(self.uploads)
        connection.execute(
            "DELETE FROM snapshot_storage_entries WHERE owner_type = 'upload' AND owner_id = ?",
            (upload_id,),
        )

    def _remove_committed_upload(self, upload: sqlite3.Row) -> None:
        upload_id = self._storage_id(upload["upload_id"])
        directory = self.uploads / upload_id
        with self.database.connect() as connection:
            if self._entry_info(directory) is None:
                connection.execute(
                    "DELETE FROM snapshot_storage_entries "
                    "WHERE owner_type = 'upload' AND owner_id = ?", (upload_id,),
                )
                return
            manifest, files = self._cleanup_manifest(upload["manifest_json"])
            if manifest["total_bytes"] != upload["reserved_bytes"]:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot upload reservation changed.", 409,
                )
            names = {f"file-{index:04d}.part" for index in range(len(files))}
            self._check_expected_tree(directory, names, set(), require_all=False, view=False)
            info, entries = self._owned_storage_entries(connection, "upload", upload_id, directory)
            for index, entry in enumerate(files):
                size = entry["size_bytes"]
                if type(size) is not int:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot upload size is invalid.", 409,
                    )
                name = f"file-{index:04d}.part"
                if self._entry_info(directory / name) is None:
                    continue
                data = self._read_cleanup_file(directory / name, size, identity=entries[name])
                if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                    raise DistributedError(
                        "snapshot_storage_recovery_required", "Snapshot upload content changed.", 409,
                    )
            self._remove_owned_directory(directory, info, entries, view=False)
            self._fsync_directory(self.uploads)
            connection.execute(
                "DELETE FROM snapshot_storage_entries "
                "WHERE owner_type = 'upload' AND owner_id = ?", (upload_id,),
            )

    def _remove_expired_snapshot(self, connection: sqlite3.Connection, snapshot: sqlite3.Row) -> None:
        snapshot_id = self._storage_id(snapshot["snapshot_id"])
        directory = self.snapshots / snapshot_id
        if self._entry_info(directory) is None:
            connection.execute(
                "DELETE FROM snapshot_storage_entries WHERE owner_type = 'snapshot' AND owner_id = ?",
                (snapshot_id,),
            )
            return
        manifest, files = self._cleanup_manifest(snapshot["manifest_json"])
        encoded = canonical_json(manifest)
        if hashlib.sha256(encoded).hexdigest() != snapshot["manifest_digest"]:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot manifest changed.", 409,
            )
        names = {"manifest.json", *(f"objects/{index:04d}" for index in range(len(files)))}
        self._check_expected_tree(directory, names, {"objects"}, require_all=False, view=False)
        info, entries = self._owned_storage_entries(connection, "snapshot", snapshot_id, directory)
        if self._entry_info(directory / "manifest.json") is not None and self._read_cleanup_file(
            directory / "manifest.json", len(encoded), identity=entries["manifest.json"],
        ) != encoded:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot manifest file changed.", 409,
            )
        for index, entry in enumerate(files):
            size = entry["size_bytes"]
            if type(size) is not int:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot object size is invalid.", 409,
                )
            name = f"objects/{index:04d}"
            if self._entry_info(directory / name) is None:
                continue
            data = self._read_cleanup_file(directory / name, size, identity=entries[name])
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise DistributedError(
                    "snapshot_storage_recovery_required", "Snapshot object content changed.", 409,
                )
        self._remove_owned_directory(directory, info, entries, view=False)
        self._fsync_directory(self.snapshots)
        connection.execute(
            "DELETE FROM snapshot_storage_entries WHERE owner_type = 'snapshot' AND owner_id = ?",
            (snapshot_id,),
        )

    def _read_cleanup_file(
        self, path: Path, size: int, *, identity: tuple[str, str, str] | None = None,
    ) -> bytes:
        try:
            before = path.lstat()
            if (
                not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_mode & 0o077 or before.st_nlink != 1 or before.st_size != size
                or (
                    identity is not None
                    and identity != ("file", str(before.st_dev), str(before.st_ino))
                )
            ):
                raise ValueError("Snapshot storage file is unsafe")
            expected = (identity[1], identity[2]) if identity is not None else None
            data = self._read_private_file(path, max(1, size), identity=expected)
            after = path.lstat()
            if (
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or len(data) != size
            ):
                raise ValueError("Snapshot storage file changed")
            return data
        except (DistributedError, OSError, ValueError) as exc:
            raise DistributedError(
                "snapshot_storage_recovery_required", "Snapshot storage file is unsafe or changed.", 409,
            ) from exc

    @staticmethod
    def _check_view_tree(root: Path, manifest: dict[str, Any]) -> None:
        try:
            paths = [entry["path"] for entry in manifest["files"]]
            if not paths or any(
                not isinstance(path, str) or PurePosixPath(path).is_absolute()
                or PurePosixPath(path).as_posix() != path or ".." in PurePosixPath(path).parts
                for path in paths
            ):
                raise ValueError("Invalid source view paths")
        except (KeyError, TypeError, ValueError) as exc:
            raise DistributedError(
                "snapshot_integrity_error", "Committed snapshot manifest is invalid.", 410,
            ) from exc
        files = set(paths)
        directories = {
            "/".join(PurePosixPath(path).parts[:index])
            for path in paths for index in range(1, len(PurePosixPath(path).parts))
        }
        SnapshotStore._check_expected_tree(root, files, directories, require_all=False, view=True)

    def _check_owned_view_entries(
        self, connection: sqlite3.Connection, snapshot_id: str, root: Path,
        manifest: dict[str, Any], *, verify_content: bool = False,
    ) -> dict[str, tuple[str, str, str]]:
        self._check_view_tree(root, manifest)
        recorded = {
            row["path"]: (row["kind"], row["device"], row["inode"])
            for row in connection.execute(
                "SELECT path, kind, device, inode FROM snapshot_view_entries WHERE snapshot_id = ?",
                (snapshot_id,),
            )
        }
        seen = self._check_recorded_tree(root, recorded, view=True)
        expected_files = {entry["path"]: entry for entry in manifest["files"]}
        if verify_content:
            for path in seen:
                if recorded[path][0] != "file":
                    continue
                expected = expected_files[path]
                data = self._read_cleanup_file(
                    root / path, expected["size_bytes"], identity=recorded[path],
                )
                if hashlib.sha256(data).hexdigest() != expected["sha256"]:
                    raise DistributedError(
                        "snapshot_view_recovery_required",
                        "Source view entry changed before cleanup.",
                        409,
                    )
        return recorded

    @staticmethod
    def _check_recorded_tree(
        root: Path, recorded: dict[str, tuple[str, str, str]], *, view: bool,
    ) -> set[str]:
        code = "snapshot_view_recovery_required" if view else "snapshot_storage_recovery_required"
        root_info = root.lstat()
        pending = [(root, "")]
        seen: set[str] = set()
        while pending:
            directory, prefix = pending.pop()
            with os.scandir(directory) as children:
                for child in children:
                    relative = f"{prefix}/{child.name}" if prefix else child.name
                    info = child.stat(follow_symlinks=False)
                    kind = "directory" if stat.S_ISDIR(info.st_mode) else "file"
                    if (
                        recorded.get(relative) != (kind, str(info.st_dev), str(info.st_ino))
                        or info.st_uid != os.getuid() or info.st_mode & 0o077
                        or info.st_dev != root_info.st_dev
                        or (kind == "file" and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
                    ):
                        raise DistributedError(code, "Snapshot entry ownership cannot be verified.", 409)
                    seen.add(relative)
                    if kind == "directory":
                        pending.append((Path(child.path), relative))
        return seen

    @staticmethod
    def _verify_recorded_entry(
        info: os.stat_result, expected: tuple[str, str, str], code: str,
    ) -> None:
        kind, device, inode = expected
        if (
            str(info.st_dev) != device or str(info.st_ino) != inode
            or info.st_uid != os.getuid() or info.st_mode & 0o077
            or (kind == "directory" and not stat.S_ISDIR(info.st_mode))
            or (kind == "file" and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
        ):
            raise DistributedError(code, "Snapshot entry changed.", 409)

    def _seal_owned_directory(
        self, root: Path, identity: os.stat_result,
        recorded: dict[str, tuple[str, str, str]], *, view: bool,
    ) -> None:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
        code = "snapshot_view_recovery_required" if view else "snapshot_storage_recovery_required"
        parent_fd = os.open(root.parent, flags)
        root_fd: int | None = None

        def seal(directory_fd: int, prefix: str) -> None:
            for name in os.listdir(directory_fd):
                relative = f"{prefix}/{name}" if prefix else name
                expected = recorded.get(relative)
                if expected is None:
                    raise DistributedError(code, "Snapshot contains an unowned entry.", 409)
                self._verify_recorded_entry(
                    os.stat(name, dir_fd=directory_fd, follow_symlinks=False), expected, code,
                )
                if expected[0] == "directory":
                    child_fd = os.open(name, flags, dir_fd=directory_fd)
                    try:
                        self._verify_recorded_entry(os.fstat(child_fd), expected, code)
                        seal(child_fd, relative)
                    finally:
                        os.close(child_fd)
                    self._verify_recorded_entry(
                        os.stat(name, dir_fd=directory_fd, follow_symlinks=False), expected, code,
                    )
            os.fchmod(directory_fd, 0o500)
            os.fsync(directory_fd)

        try:
            root_fd = os.open(root.name, flags, dir_fd=parent_fd)
            expected_root = ("directory", str(identity.st_dev), str(identity.st_ino))
            self._verify_recorded_entry(os.fstat(root_fd), expected_root, code)
            seal(root_fd, "")
            self._verify_recorded_entry(
                os.stat(root.name, dir_fd=parent_fd, follow_symlinks=False), expected_root, code,
            )
        finally:
            if root_fd is not None:
                os.close(root_fd)
            os.close(parent_fd)

    def _remove_owned_directory(
        self, root: Path, identity: os.stat_result,
        recorded: dict[str, tuple[str, str, str]], *, view: bool,
    ) -> None:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
        code = "snapshot_view_recovery_required" if view else "snapshot_storage_recovery_required"
        parent_fd = os.open(root.parent, flags)
        root_fd: int | None = None

        def remove_children(directory_fd: int, prefix: str) -> None:
            os.fchmod(directory_fd, 0o700)
            for name in os.listdir(directory_fd):
                relative = f"{prefix}/{name}" if prefix else name
                expected = recorded.get(relative)
                if expected is None:
                    raise DistributedError(
                        code,
                        "Snapshot contains an unowned entry.",
                        409,
                    )
                info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                self._verify_recorded_entry(info, expected, code)
                if expected[0] == "directory":
                    child_fd = os.open(name, flags, dir_fd=directory_fd)
                    try:
                        self._verify_recorded_entry(os.fstat(child_fd), expected, code)
                        remove_children(child_fd, relative)
                    finally:
                        os.close(child_fd)
                    self._verify_recorded_entry(
                        os.stat(name, dir_fd=directory_fd, follow_symlinks=False), expected, code,
                    )
                    os.rmdir(name, dir_fd=directory_fd)
                else:
                    os.unlink(name, dir_fd=directory_fd)

        try:
            root_fd = os.open(root.name, flags, dir_fd=parent_fd)
            expected_root = ("directory", str(identity.st_dev), str(identity.st_ino))
            self._verify_recorded_entry(os.fstat(root_fd), expected_root, code)
            remove_children(root_fd, "")
            self._verify_recorded_entry(
                os.stat(root.name, dir_fd=parent_fd, follow_symlinks=False), expected_root, code,
            )
            os.rmdir(root.name, dir_fd=parent_fd)
        finally:
            if root_fd is not None:
                os.close(root_fd)
            os.close(parent_fd)

    @staticmethod
    def _check_expected_tree(
        root: Path, files: set[str], directories: set[str], *, require_all: bool, view: bool,
    ) -> None:
        code = "snapshot_view_recovery_required" if view else "snapshot_storage_recovery_required"
        root_info = root.lstat()
        if (
            not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid()
            or root_info.st_mode & 0o077
        ):
            raise DistributedError(code, "Snapshot directory is unsafe.", 409)
        seen_files: set[str] = set()
        seen_directories: set[str] = set()
        pending = [(root, "")]
        while pending:
            directory, prefix = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    relative = f"{prefix}/{entry.name}" if prefix else entry.name
                    info = entry.stat(follow_symlinks=False)
                    if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_dev != root_info.st_dev:
                        raise DistributedError(code, "Snapshot directory contains unsafe entries.", 409)
                    if relative in directories and stat.S_ISDIR(info.st_mode):
                        seen_directories.add(relative)
                        pending.append((Path(entry.path), relative))
                    elif relative in files and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                        seen_files.add(relative)
                    else:
                        raise DistributedError(code, "Snapshot directory contains unowned entries.", 409)
        if require_all and (seen_files != files or seen_directories != directories):
            raise DistributedError(code, "Snapshot directory is incomplete.", 409)
        current = root.lstat()
        if (root_info.st_dev, root_info.st_ino) != (current.st_dev, current.st_ino):
            raise DistributedError(code, "Snapshot directory changed during cleanup.", 409)

    @staticmethod
    def _entry_info(path: Path) -> os.stat_result | None:
        try:
            return path.lstat()
        except FileNotFoundError:
            return None

    @staticmethod
    def _publish_directory(source: Path, destination: Path, *, view: bool) -> None:
        if source.parent != destination.parent:
            raise ValueError("Snapshot publication requires a shared parent directory")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
        parent_fd = os.open(source.parent, flags)
        try:
            try:
                rename = ctypes.CDLL(None, use_errno=True).renameat2
            except AttributeError as exc:
                raise DistributedError(
                    "snapshot_publication_unavailable",
                    "Atomic no-replace snapshot publication is unavailable.",
                    503,
                ) from exc
            rename.argtypes = (
                ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
            )
            rename.restype = ctypes.c_int
            result = rename(
                parent_fd, os.fsencode(source.name), parent_fd, os.fsencode(destination.name),
                _RENAME_NOREPLACE,
            )
            if result == 0:
                return
            error = ctypes.get_errno()
            if error in {errno.EEXIST, errno.ENOTEMPTY}:
                code = "snapshot_view_recovery_required" if view else "snapshot_storage_recovery_required"
                raise DistributedError(code, "Snapshot publication destination already exists.", 409)
            if error in {errno.ENOSYS, errno.EINVAL, errno.EPERM, errno.EOPNOTSUPP}:
                raise DistributedError(
                    "snapshot_publication_unavailable",
                    "Atomic no-replace snapshot publication is unavailable.",
                    503,
                )
            raise OSError(error, os.strerror(error), destination)
        finally:
            os.close(parent_fd)

    def _verify_source_view(
        self, view: Path, manifest: dict[str, Any],
        cancellation: threading.Event | None = None,
    ) -> os.stat_result:
        try:
            info = view.lstat()
        except OSError as exc:
            raise DistributedError("snapshot_integrity_error", "Committed source view is unavailable.", 410) from exc
        if (
            not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077
        ):
            raise DistributedError("snapshot_integrity_error", "Committed source view is unsafe.", 410)
        index = RepositoryIndex(view)
        for entry in manifest["files"]:
            try:
                data = index.read_file_bytes(
                    entry["path"], max_bytes=self.limits.max_file_bytes, cancellation=cancellation,
                )
            except InterruptedError:
                raise
            except OSError as exc:
                raise DistributedError("snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410) from exc
            if (
                data is None or len(data) != entry["size_bytes"]
                or hashlib.sha256(data).hexdigest() != entry["sha256"]
            ):
                raise DistributedError("snapshot_integrity_error", "Committed source view changed.", 410)
        try:
            current = view.lstat()
        except OSError as exc:
            raise DistributedError("snapshot_integrity_error", "Committed source view is unavailable.", 410) from exc
        if (
            not stat.S_ISDIR(current.st_mode) or current.st_uid != os.getuid()
            or current.st_mode & 0o077
            or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino)
        ):
            raise DistributedError("snapshot_integrity_error", "Committed source view changed.", 410)
        return info

    def _remove_orphaned_snapshot_dirs(self) -> None:
        with self.database.connect() as connection:
            known = {
                row["snapshot_id"]
                for row in connection.execute("SELECT snapshot_id FROM immutable_snapshots")
            }
        for path in self.snapshots.iterdir():
            if path.name not in known:
                _logger.warning("Unowned snapshot data retained for review: %r", path.name)

    def _remove_orphan_upload_dirs(self) -> None:
        with self.database.connect() as connection:
            known = {
                row["upload_id"]
                for row in connection.execute("SELECT upload_id FROM snapshot_uploads")
            }
        for path in self.uploads.iterdir():
            if path.name not in known:
                _logger.warning("Unowned upload data retained for review: %r", path.name)

    @classmethod
    def _private_directory(cls, path: Path) -> None:
        checked_path(path)
        if path.exists():
            info = path.lstat()
            if (
                not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("Snapshot storage directory must be private and owned by this user")
            return
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            cls._private_directory(path)

    @classmethod
    def _remove_tree(cls, path: Path) -> None:
        if path.is_symlink():
            raise ValueError("Snapshot cleanup refuses symlink paths")
        if path.exists():
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                for current, directories, _ in os.walk(path, topdown=False, followlinks=False):
                    for directory in directories:
                        child = Path(current) / directory
                        child_info = child.lstat()
                        if stat.S_ISDIR(child_info.st_mode) and not stat.S_ISLNK(child_info.st_mode):
                            os.chmod(child, 0o700)
                    os.chmod(current, 0o700)
                shutil.rmtree(path)
            else:
                path.unlink()

    @staticmethod
    def _write_all(descriptor: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("Snapshot write made no progress")
            view = view[written:]

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


class _SnapshotRepositoryIndex(RepositoryIndex):
    """Index only manifest-verified bytes, retaining a stable in-memory view."""

    def __init__(
        self, root: Path, manifest: dict[str, Any], max_file_bytes: int,
        expected_view: os.stat_result, check_available: Callable[[], object],
        cancellation: threading.Event | None = None,
    ) -> None:
        try:
            super().__init__(root)
        except (OSError, ValueError) as exc:
            raise DistributedError(
                "snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410,
            ) from exc
        self._view_path = root
        self._view_identity = (expected_view.st_dev, expected_view.st_ino)
        self._check_available = check_available
        self._expected = {
            entry["path"]: (entry["size_bytes"], entry["sha256"])
            for entry in manifest["files"]
        }
        self._max_source_bytes = max_file_bytes
        self._authority_lock = threading.Lock()
        try:
            self._root_fd = os.open(
                root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
            )
        except OSError as exc:
            raise DistributedError(
                "snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410,
            ) from exc
        installed = False
        try:
            self._root_finalizer = weakref.finalize(self, os.close, self._root_fd)
            installed = True
        finally:
            if not installed:
                os.close(self._root_fd)
        ready = False
        try:
            self._check_available()
            with self._authority_lock:
                self._check_view_locked()
            self._capture(cancellation)
            self._check_available()
            with self._authority_lock:
                self._check_view_locked()
            ready = True
        finally:
            if not ready:
                self._root_finalizer()

    def _check_view_locked(self) -> None:
        if not self._root_finalizer.alive:
            raise DistributedError("snapshot_integrity_error", "Committed source view is closed.", 410)
        try:
            views = (os.fstat(self._root_fd), self._view_path.lstat(), self.root.lstat())
        except OSError as exc:
            raise DistributedError(
                "snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410,
            ) from exc
        if any(
            not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or (info.st_dev, info.st_ino) != self._view_identity
            for info in views
        ):
            raise DistributedError("snapshot_integrity_error", "Committed source view changed.", 410)

    def _read_verified(
        self, path: str, maximum: int, cancellation: threading.Event | None,
    ) -> bytes:
        expected = self._expected[path]
        if expected[0] > maximum:
            raise OSError("Source snapshot target exceeds the configured byte limit")
        with self._authority_lock:
            self._check_view_locked()
            try:
                data = _read_workspace_bytes(self._root_fd, path, maximum, cancellation)
            except InterruptedError:
                raise
            except OSError as exc:
                raise DistributedError(
                    "snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410,
                ) from exc
            if data is None:
                raise DistributedError(
                    "snapshot_integrity_error", "Committed source view is unsafe or unavailable.", 410,
                )
            if len(data) != expected[0] or hashlib.sha256(data).hexdigest() != expected[1]:
                raise DistributedError(
                    "snapshot_integrity_error",
                    "Repository index observed source bytes inconsistent with the manifest.",
                    410,
                )
            self._check_view_locked()
        return data

    def read_file_bytes(
        self,
        path: str,
        *,
        max_bytes: int | None = None,
        cancellation: threading.Event | None = None,
    ) -> bytes | None:
        maximum = self._source_read_limit(path, max_bytes)
        if cancellation and cancellation.is_set():
            raise InterruptedError("Source snapshot capture cancelled")
        self._check_available()
        if path not in self._expected:
            with self._authority_lock:
                self._check_view_locked()
            return None
        data = self._read_verified(path, maximum, cancellation)
        self._check_available()
        return data

    def verify_sources(self) -> dict[str, object]:
        self._check_available()
        for path in self._expected:
            self._read_verified(path, self._max_source_bytes, None)
        self._check_available()
        return {"verified_files": len(self._expected), "manifest_files": len(self._expected)}

    @staticmethod
    def _count_syntax_tokens(
        source: str, remaining: int, deadline: float, cancellation: threading.Event | None,
    ) -> tuple[int, bool, bool, bool]:
        count = 0
        try:
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if cancellation and cancellation.is_set():
                    raise InterruptedError("Snapshot source capture cancelled")
                if time.monotonic() > deadline:
                    return count, False, True, False
                count += 1
                if count > remaining:
                    return count, True, False, False
                if token.type == tokenize.NAME and len(token.string) > _MAX_SNAPSHOT_IDENTIFIER_CHARS:
                    return count, False, False, True
        except (tokenize.TokenError, IndentationError):
            pass
        return count, False, False, False

    def _capture(self, cancellation: threading.Event | None) -> None:
        deadline = time.monotonic() + self.limits.max_scan_seconds
        diagnostics: list[dict[str, Any]] = []
        reasons: set[str] = set()
        directories: set[str] = set()
        indexed_bytes = 0
        processed = 0
        remaining_tokens = _MAX_SNAPSHOT_SYNTAX_TOKENS
        syntax_budget = _SyntaxRecordBudget(
            _MAX_SNAPSHOT_SYNTAX_RECORDS, _MAX_SNAPSHOT_SYNTAX_RECORD_CHARS,
        )
        complete = True
        for path, (size, digest) in sorted(self._expected.items()):
            if cancellation and cancellation.is_set():
                raise InterruptedError("Snapshot source capture cancelled")
            if time.monotonic() > deadline:
                reasons.add("maximum_scan_duration")
                complete = False
                break
            parts = PurePosixPath(path).parts
            parents = {"/".join(parts[:index]) for index in range(1, len(parts))}
            additional = parents - directories
            if 1 + len(directories) + len(additional) > self.limits.max_files:
                reasons.add("maximum_indexed_paths")
                complete = False
                break
            directories.update(additional)
            if len(parts) - 1 > self.limits.max_depth:
                reasons.add("maximum_directory_depth")
                complete = False
                continue
            processed += 1
            if processed > self.limits.max_files:
                reasons.add("maximum_indexed_files")
                complete = False
                break
            if size > self.limits.max_file_bytes:
                diagnostics.append(self._diagnostic(
                    path, "file_size_limit", "File exceeds maximum indexed file size",
                ))
                continue
            if indexed_bytes + size > self.limits.max_total_bytes:
                reasons.add("maximum_total_indexed_bytes")
                complete = False
                break
            data = self._read_verified(path, self._max_source_bytes, cancellation)
            try:
                source = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise DistributedError("snapshot_integrity_error", "Manifest source is not UTF-8.", 410) from exc
            if "\x00" in source:
                raise DistributedError("snapshot_integrity_error", "Manifest source contains NUL bytes.", 410)
            parse_python = True
            if PurePosixPath(path).suffix.lower() in {".py", ".pyi"}:
                count, exceeded, timed_out, long_identifier = self._count_syntax_tokens(
                    source, remaining_tokens, deadline, cancellation,
                )
                if timed_out:
                    reasons.add("maximum_scan_duration")
                    complete = False
                    break
                if exceeded or long_identifier:
                    remaining_tokens = 0
                    parse_python = False
                    reason = (
                        "maximum_snapshot_identifier_length" if long_identifier
                        else "maximum_snapshot_syntax_tokens"
                    )
                    reasons.add(reason)
                    complete = False
                    diagnostics.append(self._diagnostic(
                        path, "syntax_index_limit",
                        "Snapshot identifier length exceeded the limit" if long_identifier
                        else "Snapshot syntax token budget was exhausted",
                    ))
                else:
                    remaining_tokens -= count
            try:
                item = self._parse_file(
                    path, source, len(data), None, digest, diagnostics,
                    parse_python=parse_python, syntax_budget=syntax_budget,
                )
            except _SyntaxBudgetExceeded:
                reasons.add("maximum_snapshot_syntax_records")
                complete = False
                diagnostics.append(self._diagnostic(
                    path, "syntax_index_limit", "Snapshot syntax record budget was exhausted",
                ))
                item = self._parse_file(
                    path, source, len(data), None, digest, diagnostics, parse_python=False,
                )
            except RecursionError:
                reasons.add("maximum_snapshot_syntax_depth")
                complete = False
                diagnostics.append(self._diagnostic(
                    path, "syntax_index_limit", "Snapshot syntax depth exceeded the parser limit",
                ))
                item = self._parse_file(
                    path, source, len(data), None, digest, diagnostics, parse_python=False,
                )
            item.diagnostics = [entry for entry in diagnostics if entry["path"] == path]
            self._files[path] = item
            indexed_bytes += len(data)
            if cancellation and cancellation.is_set():
                raise InterruptedError("Snapshot source capture cancelled")
            if time.monotonic() > deadline:
                reasons.add("maximum_scan_duration")
                complete = False
                break
        self._directories = directories
        self._diagnostics = diagnostics[:self.limits.max_diagnostic_results]
        if len(diagnostics) > self.limits.max_diagnostic_results:
            reasons.add("maximum_diagnostic_results")
        self._truncation_reasons = sorted(reasons)
        self._indexed_bytes = indexed_bytes
        self._scan_complete = complete

    def _refresh(
        self, cancellation: threading.Event | None, *, refresh_paths: frozenset[str] = frozenset(),
    ) -> None:
        if cancellation and cancellation.is_set():
            raise InterruptedError("Repository intelligence query cancelled")
        self._check_available()
        with self._authority_lock:
            self._check_view_locked()

    def close(self) -> None:
        with self._authority_lock:
            self._root_finalizer()


class SnapshotSource:
    """Read-only adapter from a committed snapshot into Phase 2/3 repository intelligence."""

    def __init__(
        self, store: SnapshotStore, status: dict[str, object], *,
        cancellation: threading.Event | None = None,
    ) -> None:
        self.store = store
        self.status = status
        self.manifest = status["manifest"]
        self.root = store.views / str(status["snapshot_id"])
        expected = hashlib.sha256(canonical_json(self.manifest)).hexdigest()
        if expected != status["manifest_digest"]:
            raise DistributedError("snapshot_integrity_error", "Committed snapshot manifest failed integrity validation.", 410)
        snapshot_directory = store.snapshots / str(status["snapshot_id"])

        def read_object(index: int, entry: dict[str, object]) -> bytes:
            try:
                data = store._read_private_file(
                    snapshot_directory / "objects" / f"{index:04d}",
                    store.limits.max_file_bytes,
                )
            except InterruptedError:
                raise
            except OSError as exc:
                raise DistributedError(
                    "snapshot_integrity_error", "Committed snapshot object is unsafe or unavailable.", 410,
                ) from exc
            if (
                len(data) != entry["size_bytes"]
                or hashlib.sha256(data).hexdigest() != entry["sha256"]
            ):
                raise DistributedError(
                    "snapshot_integrity_error", "Committed snapshot object failed integrity validation.", 410,
                )
            return data

        files: list[tuple[dict[str, object], bytes]] = []
        for index, entry in enumerate(self.manifest["files"]):
            if cancellation and cancellation.is_set():
                raise InterruptedError("Snapshot source capture cancelled")
            files.append((entry, read_object(index, entry)))
        store._materialize_view(
            str(status["snapshot_id"]), self.manifest, files, cancellation,
        )
        if cancellation and cancellation.is_set():
            raise InterruptedError("Snapshot source capture cancelled")
        view_info = store._verify_source_view(self.root, self.manifest, cancellation)
        self.index = _SnapshotRepositoryIndex(
            self.root, self.manifest, store.limits.max_file_bytes, view_info,
            partial(store.snapshot_status, str(status["project_id"]), str(status["snapshot_id"])),
            cancellation,
        )

    def verify_indexed_sources(self) -> dict[str, object]:
        return self.index.verify_sources()

    def query(self, operation: str, arguments: dict[str, str] | None = None) -> dict[str, Any]:
        self.verify_indexed_sources()
        return self.index.query(operation, arguments or {})

    def build_context(self, task: str):
        from synai.coding_agent.context import ContextEngine, ContextRequest

        self.verify_indexed_sources()
        return ContextEngine().build(ContextRequest(task, self.index))

    def close(self) -> None:
        self.index.close()

    def __enter__(self) -> SnapshotSource:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _require_id(value: str) -> None:
    if not isinstance(value, str) or len(value) != 32 or any(ch not in "0123456789abcdef" for ch in value):
        raise DistributedError("upload_not_found", "Snapshot upload was not found.", 404)

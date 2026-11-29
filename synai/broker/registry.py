from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path

from synai.broker.config import BrokerConfig
from synai.broker.filesystem import Directory, mount_identity
from synai.broker.protocol import (
    BrokerError,
    LIFECYCLE_KINDS,
    TaskClaim,
    TOOL_KINDS,
    verify_claim,
)
from synai.broker.reconciliation import (
    RECONCILIATION_FENCE_PREFIX,
    ReconciliationRequest,
    reconciliation_fence,
    verify_reconciliation_request,
)


TASK_STATES = frozenset({
    "preparing", "ready", "running", "cancelling", "completed", "failed",
    "interrupted", "uncertain", "cleaning_up", "removed",
})
_TRANSITIONS = {
    "preparing": {"ready", "failed", "cleaning_up", "interrupted", "uncertain"},
    "ready": {"running", "cleaning_up", "failed", "interrupted", "uncertain"},
    "running": {"cancelling", "completed", "failed", "interrupted", "uncertain"},
    "cancelling": {"failed", "interrupted", "uncertain", "cleaning_up"},
    "completed": {"cleaning_up"},
    "failed": {"cleaning_up"},
    "interrupted": {"cleaning_up", "uncertain"},
    "uncertain": {"cleaning_up"},
    "cleaning_up": {"removed", "uncertain"},
    "removed": set(),
}


class RegistryTrust(StrEnum):
    STORAGE_UNVERIFIED = "state_storage_unverified"
    NOT_OPENED = "storage_verified_registry_not_opened"
    RECOVERABLE = "registry_verified_recoverable"
    UNAVAILABLE = "registry_unavailable"
    CORRUPT = "registry_corrupt"
    MISMATCH = "registry_identity_mismatch"
    RECOVERY_INCOMPLETE = "recovery_incomplete"
    COMPLETE = "recovery_verified_complete"


class BrokerRegistry:
    """Private durable task, operation, request-replay and ownership ledger."""

    def __init__(self, config: BrokerConfig, *, storage_owner: tuple[int, int] | None = None) -> None:
        self.config = config
        # Physical file custody may belong to a separate registry-owner identity;
        # the Broker policy identity (config.service_uid/gid) is unchanged.
        self.storage_owner = (
            (config.service_uid, config.service_gid) if storage_owner is None else storage_owner
        )
        if (
            len(self.storage_owner) != 2
            or any(type(value) is not int or value < 0 for value in self.storage_owner)
        ):
            raise ValueError("Registry storage owner must be a (uid, gid) pair")
        self.path = config.state_dir / "broker.sqlite3"
        self.seal_path = config.state_dir / "registry-identity.json"
        self.dirty_path = config.state_dir / "registry-interrupted"
        self.trust = RegistryTrust.STORAGE_UNVERIFIED
        self.failure_code: str | None = None
        self.failure_callback: Callable[[str], None] | None = None
        self.storage_check: Callable[[], bool] | None = None
        self.directory_factory: Callable[[], Directory] | None = None
        # Explicit offline VFS binding (synai.broker.registry_vfs); None keeps
        # the default SQLite VFS path unchanged.
        self.connection_factory: Callable[[Directory, str], sqlite3.Connection] | None = None
        self._lock = threading.RLock()
        self._initializing_thread: int | None = None
        self._directory: Directory | None = None
        self._database_identity: tuple[int, int, int] | None = None

    def _state_directory(self) -> Directory:
        if self._directory is None:
            self._directory = self.directory_factory() if self.directory_factory is not None else Directory(
                self.config.state_dir, owner_uid=self.storage_owner[0],
                owner_gid=self.storage_owner[1], private=True,
            )
        self._directory.revalidate()
        return self._directory

    def close(self) -> None:
        if self._directory is not None:
            self._directory.close()
            self._directory = None

    @property
    def _initializing(self) -> bool:
        return self._initializing_thread == threading.get_ident()

    def fail(self, state: RegistryTrust, code: str) -> None:
        self.trust = state
        self.failure_code = code
        if self.failure_callback is not None:
            self.failure_callback(code)

    def require_execution_authority(self) -> None:
        if self.failure_code is not None or self.trust not in {
            RegistryTrust.RECOVERABLE, RegistryTrust.COMPLETE,
        }:
            raise BrokerError("registry_unavailable", "Registry authority does not permit new work or slot reuse.", 503)

    def status(self) -> dict[str, object]:
        authority = self.failure_code in {None, "recovery_incomplete"} and self.trust in {
            RegistryTrust.RECOVERABLE, RegistryTrust.RECOVERY_INCOMPLETE,
            RegistryTrust.COMPLETE,
        }
        return {
            "state": self.trust.value,
            "error_code": self.failure_code,
            "operator_intervention_required": self.failure_code is not None,
            "ownership_authority_available": authority,
            "container_identity_unavailable": not authority,
            "containment_unresolved": self.failure_code is not None,
        }

    @contextmanager
    def _serialized(self) -> Iterator[None]:
        if not self._lock.acquire(timeout=2):
            self.fail(RegistryTrust.UNAVAILABLE, "registry_busy")
            raise BrokerError("registry_busy", "Registry access did not complete within its bound.", 503)
        try:
            yield
        finally:
            self._lock.release()

    def _policy_digest(self) -> str:
        from synai.broker.storage_inspector import inventory_generation
        policy = {
            "inventory": inventory_generation(self.config.storage_roles),
            "slots": [repr(slot) for slot in self.config.quota_slots],
            "uid": self.config.service_uid, "gid": self.config.service_gid,
            "claim_key": self.config.claim_key.hex(),
            "image": self.config.image, "profile": repr(self.config.profile),
        }
        if self.config.runtime_storage_config_digest is not None or self.config.runtime_containers_config_digest is not None:
            policy["runtime_storage"] = {
                "storage_config": self.config.runtime_storage_config_digest,
                "containers_config": self.config.runtime_containers_config_digest,
                "reserve_bytes": self.config.quota_reserve_bytes,
                "reserve_inodes": self.config.quota_reserve_inodes,
                "volume_bytes": self.config.quota_volume_bytes,
                "volume_inodes": self.config.quota_volume_inodes,
            }
        if self.storage_owner != (self.config.service_uid, self.config.service_gid):
            # Added only for split custody so historical shared-identity seals
            # keep their digest; a custody change can never silently re-adopt.
            policy["storage_owner"] = list(self.storage_owner)
        return hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()

    def _identity(self) -> dict[str, object]:
        directory = self._state_directory()
        descriptor = directory.open(self.path.name, os.O_RDONLY | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        identity = mount_identity(descriptor)
        if self._database_identity is not None and identity != self._database_identity:
            os.close(descriptor)
            raise BrokerError("registry_identity_mismatch", "Registry descriptor identity changed.", 503)
        self._database_identity = identity
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_size > 512 * 1024 * 1024
        ):
            os.close(descriptor)
            raise BrokerError("registry_identity_mismatch", "Registry identity is unsafe.", 503)
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb") as source:
            for chunk in iter(lambda: source.read(65536), b""):
                digest.update(chunk)
        return {
            "schema_version": 1, "device": info.st_dev, "inode": info.st_ino,
            "sha256": digest.hexdigest(), "policy": self._policy_digest(),
        }

    def _sync_directory(self) -> None:
        os.fsync(self._state_directory().fd)

    def _seal(self) -> None:
        temporary = self.seal_path.with_suffix(".pending")
        directory = self._state_directory()
        descriptor = directory.open(temporary.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as target:
            directory.verify_file(temporary.name, target.fileno())
            json.dump(self._identity(), target, sort_keys=True)
            directory.verify_file(temporary.name, target.fileno())
            target.flush()
            os.fsync(target.fileno())
            directory.verify_file(temporary.name, target.fileno())
        directory.revalidate()
        directory.replace_file(temporary.name, self.seal_path.name)
        self._sync_directory()

    def _verify_seal(self) -> None:
        directory = self._state_directory()
        if self._exists(self.dirty_path) or self._exists(self.seal_path.with_suffix(".pending")):
            raise BrokerError("registry_recovery_evidence_missing", "Registry access was interrupted; operator recovery is required.", 503)
        for suffix in ("-wal", "-shm", "-journal"):
            if self._exists(self.path.with_name(self.path.name + suffix)):
                raise BrokerError("registry_journal_unexpected", "Registry journal evidence requires operator recovery.", 503)
        descriptor = directory.open(self.seal_path.name, os.O_RDONLY | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_size > 4096:
                raise BrokerError("registry_identity_mismatch", "Registry seal is unsafe.", 503)
            data = os.read(descriptor, 4097)
        finally:
            os.close(descriptor)
        try:
            seal = json.loads(data)
        except (ValueError, UnicodeError) as exc:
            raise BrokerError("registry_identity_mismatch", "Registry seal is invalid.", 503) from exc
        if seal != self._identity():
            raise BrokerError("registry_identity_mismatch", "Registry or storage policy changed; operator recovery is required.", 503)

    def _exists(self, path: Path) -> bool:
        directory = self._state_directory()
        try:
            descriptor = directory.open(path.name, os.O_PATH)
        except FileNotFoundError:
            directory.forget_file(path.name)
            return False
        else:
            os.close(descriptor)
            return True

    def _verify_sidecar(self, suffix: str) -> bool:
        directory = self._state_directory()
        try:
            descriptor = directory.open(self.path.name + suffix, os.O_RDONLY | os.O_NONBLOCK)
        except FileNotFoundError:
            directory.forget_file(self.path.name + suffix)
            return False
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode) or info.st_uid != self.storage_owner[0]
                or info.st_gid != self.storage_owner[1] or info.st_mode & 0o077
                or mount_identity(descriptor)[2] != mount_identity(directory.fd)[2]
            ):
                raise BrokerError("registry_identity_mismatch", "SQLite sidecar filesystem identity is unsafe.", 503)
            return True
        finally:
            os.close(descriptor)

    def initialize(self, *, storage_verified: bool = False, provision: bool = False,
                   adopt_legacy: bool = False) -> None:
        """Provisioning/adoption are explicit offline operator actions, never service startup."""
        if not storage_verified:
            self.fail(RegistryTrust.STORAGE_UNVERIFIED, "state_storage_unverified")
            raise BrokerError("state_storage_unverified", "Bounded registry storage is not verified.", 503)
        self.trust = RegistryTrust.NOT_OPENED
        try:
            with self._serialized():
                if not self._exists(self.path):
                    if not provision or self._exists(self.seal_path) or self._exists(self.dirty_path):
                        raise BrokerError("registry_unavailable", "Historical registry is missing; no replacement will be created.", 503)
                    descriptor = self._state_directory().open(self.path.name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                    os.close(descriptor)
                elif not self._exists(self.seal_path) and not adopt_legacy:
                    raise BrokerError("registry_recovery_evidence_missing", "Registry identity evidence is missing; operator adoption is required.", 503)
                if self._exists(self.seal_path):
                    self._verify_seal()
                elif self._exists(self.dirty_path):
                    raise BrokerError("registry_recovery_evidence_missing", "Interrupted provisioning requires operator recovery.", 503)
                self._initializing_thread = threading.get_ident()
                try:
                    self._initialize_schema()
                    self.verify_ownership()
                finally:
                    self._initializing_thread = None
                self.trust = RegistryTrust.RECOVERABLE
                self.failure_code = None
        except (BrokerError, OSError, sqlite3.Error) as exc:
            self._access_failed(exc)
            raise

    def _initialize_schema(self) -> None:
        info = os.fstat(self._state_directory().fd)
        if (
            not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o077
        ):
            raise ValueError("Broker state directory must be private and owned by the Broker identity")
        with self.connect() as connection:
            if self._exists(self.seal_path):
                expected = {
                    "broker_tasks", "broker_operations", "broker_containers",
                    "broker_request_nonces", "broker_slots", "broker_storage_roles",
                }
                tables = {row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'",
                )}
                if not expected.issubset(tables):
                    raise BrokerError("registry_corrupt", "Historical registry schema is incomplete.", 503)
                self._verify_ownership(connection)
            connection.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS broker_tasks (
                    task_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    snapshot_digest TEXT NOT NULL,
                    allocation_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    image_digest TEXT NOT NULL,
                    plan_digest TEXT NOT NULL,
                    policy_decision_id TEXT NOT NULL,
                    policy_version INTEGER NOT NULL,
                    approval_id TEXT NOT NULL,
                    slot_id TEXT,
                    slot_owner_token_hash TEXT,
                    lease_generation INTEGER NOT NULL,
                    fencing_token_hash TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_operations (
                    operation_id TEXT PRIMARY KEY,
                    claim_id TEXT NOT NULL UNIQUE,
                    replay_nonce TEXT NOT NULL UNIQUE,
                    request_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL REFERENCES broker_tasks(task_id),
                    kind TEXT NOT NULL,
                    state TEXT NOT NULL,
                    request_digest TEXT NOT NULL,
                    claim_json TEXT,
                    claim_signature TEXT,
                    result_json TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_containers (
                    task_id TEXT PRIMARY KEY REFERENCES broker_tasks(task_id),
                    allocation_id TEXT NOT NULL UNIQUE,
                    container_id TEXT UNIQUE,
                    image_digest TEXT NOT NULL,
                    snapshot_digest TEXT NOT NULL,
                    resource_profile TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    lifecycle_state TEXT NOT NULL,
                    termination_evidence TEXT,
                    cleanup_evidence TEXT,
                    reconciliation_evidence TEXT
                );
                CREATE TABLE IF NOT EXISTS broker_request_nonces (
                    nonce TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_slots (
                    slot_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    filesystem_uuid TEXT NOT NULL,
                    project_id INTEGER NOT NULL,
                    byte_limit INTEGER NOT NULL,
                    inode_limit INTEGER NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('free', 'allocated', 'release_pending', 'quarantined')),
                    task_id TEXT UNIQUE,
                    allocation_id TEXT UNIQUE,
                    owner_token_hash TEXT,
                    release_evidence TEXT,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_reconciliation_requests (
                    request_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    allocation_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    lease_generation INTEGER NOT NULL,
                    request_digest TEXT NOT NULL,
                    evidence_json TEXT,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broker_storage_roles (
                    role_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    path TEXT NOT NULL,
                    mount_path TEXT NOT NULL,
                    filesystem_uuid TEXT NOT NULL,
                    project_id INTEGER NOT NULL,
                    byte_limit INTEGER NOT NULL,
                    inode_limit INTEGER NOT NULL,
                    owner_uid INTEGER NOT NULL,
                    owner_gid INTEGER NOT NULL,
                    policy_generation TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
            """)
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(broker_operations)")
            }
            for column in (
                "claim_id", "replay_nonce", "request_id", "claim_json", "claim_signature",
            ):
                if column not in columns:
                    connection.execute(f"ALTER TABLE broker_operations ADD COLUMN {column} TEXT")
            container_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(broker_containers)")
            }
            if "reconciliation_evidence" not in container_columns:
                connection.execute("ALTER TABLE broker_containers ADD COLUMN reconciliation_evidence TEXT")
            task_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(broker_tasks)")
            }
            if "allocation_id" not in task_columns:
                connection.execute("ALTER TABLE broker_tasks ADD COLUMN allocation_id TEXT")
            if "slot_id" not in task_columns:
                connection.execute("ALTER TABLE broker_tasks ADD COLUMN slot_id TEXT")
            if "slot_owner_token_hash" not in task_columns:
                connection.execute("ALTER TABLE broker_tasks ADD COLUMN slot_owner_token_hash TEXT")
            for slot in self.config.quota_slots:
                connection.execute(
                    "INSERT OR IGNORE INTO broker_slots(slot_id, path, filesystem_uuid, project_id, "
                    "byte_limit, inode_limit, state, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'free', ?)",
                    (
                        slot.slot_id, str(slot.path), slot.filesystem_uuid, slot.project_id,
                        slot.byte_limit, slot.inode_limit, int(time.time()),
                    ),
                )
            from synai.broker.storage_inspector import inventory_generation
            generation = inventory_generation(self.config.storage_roles)
            for role in self.config.storage_roles:
                connection.execute(
                    "INSERT OR IGNORE INTO broker_storage_roles "
                    "(role_id, kind, path, mount_path, filesystem_uuid, project_id, "
                    "byte_limit, inode_limit, owner_uid, owner_gid, policy_generation, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        role.role_id, role.kind, str(role.path), str(role.mount_path),
                        role.filesystem_uuid, role.project_id, role.byte_limit,
                        role.inode_limit, role.owner_uid, role.owner_gid,
                        generation, int(time.time()),
                    ),
                )
            connection.executescript("""
                CREATE UNIQUE INDEX IF NOT EXISTS broker_operation_claim_id
                    ON broker_operations(claim_id) WHERE claim_id IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS broker_operation_replay_nonce
                    ON broker_operations(replay_nonce) WHERE replay_nonce IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS broker_operation_request_id
                    ON broker_operations(request_id) WHERE request_id IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS broker_slot_owner_token
                    ON broker_slots(owner_token_hash) WHERE owner_token_hash IS NOT NULL;
            """)
            connection.execute("BEGIN IMMEDIATE")
            try:
                for row in connection.execute(
                    "SELECT task_id FROM broker_slots WHERE state = 'release_pending' AND task_id IS NOT NULL",
                ).fetchall():
                    self._fence_pending_slot_release(connection, row["task_id"], int(time.time()))
                connection.execute(
                    "UPDATE broker_operations SET state = 'uncertain', updated_at = ? "
                        "WHERE state IN ('claimed', 'running')",
                    (int(time.time()),),
                )
                connection.execute(
                    "UPDATE broker_tasks SET state = 'uncertain', updated_at = ? "
                    "WHERE state IN ('preparing', 'running', 'cancelling', 'cleaning_up')",
                    (int(time.time()),),
                )
                connection.execute(
                    "UPDATE broker_tasks SET state = 'uncertain', updated_at = ? "
                    "WHERE state = 'ready' AND task_id IN "
                    "(SELECT task_id FROM broker_operations WHERE state = 'uncertain')",
                    (int(time.time()),),
                )
                connection.execute(
                    "UPDATE broker_containers SET lifecycle_state = 'quarantined' "
                    "WHERE lifecycle_state IN ('owned', 'allocating') AND task_id IN "
                    "(SELECT task_id FROM broker_tasks WHERE state = 'uncertain')",
                )
                connection.execute(
                    "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                    "WHERE state IN ('allocated', 'release_pending') AND task_id IN "
                    "(SELECT task_id FROM broker_tasks WHERE state = 'uncertain')",
                    (int(time.time()),),
                )
                connection.execute(
                    "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                    "WHERE state = 'release_pending' AND task_id IN "
                    "(SELECT task_id FROM broker_operations WHERE state = 'uncertain')",
                    (int(time.time()),),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        descriptor = self._state_directory().open(self.path.name, os.O_RDWR)
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)

    def verify_ownership(self) -> None:
        with self.connect() as connection:
            self._verify_ownership(connection)

    @staticmethod
    def _verify_ownership(connection: sqlite3.Connection) -> None:
        if connection.execute("""
                SELECT 1 FROM broker_containers c
                LEFT JOIN broker_tasks t ON t.task_id = c.task_id
                WHERE t.task_id IS NULL OR c.allocation_id IS NOT t.allocation_id
                   OR c.image_digest IS NOT t.image_digest
                   OR c.snapshot_digest IS NOT t.snapshot_digest
                   OR c.resource_profile IS NOT t.profile LIMIT 1
            """).fetchone() is not None:
            raise BrokerError("registry_identity_mismatch", "Container ownership history is inconsistent.", 503)
        if connection.execute("""
                SELECT 1 FROM broker_slots s LEFT JOIN broker_tasks t ON t.task_id = s.task_id
                WHERE (s.state = 'free' AND (s.task_id IS NOT NULL OR s.allocation_id IS NOT NULL))
                   OR (s.state != 'free' AND (
                       t.task_id IS NULL OR t.slot_id IS NOT s.slot_id
                       OR t.allocation_id IS NOT s.allocation_id
                       OR t.slot_owner_token_hash IS NOT s.owner_token_hash)) LIMIT 1
            """).fetchone() is not None:
            raise BrokerError("registry_identity_mismatch", "Quota-slot ownership history is inconsistent.", 503)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if not self._initializing and self.storage_check is not None and not self.storage_check():
            self.fail(RegistryTrust.STORAGE_UNVERIFIED, "state_storage_unverified")
            raise BrokerError("state_storage_unverified", "Bounded registry storage is unavailable.", 503)
        with self._serialized():
            connection = None
            try:
                if self.failure_code not in {None, "recovery_incomplete"} and not self._initializing:
                    raise BrokerError(self.failure_code, "Registry trust is revoked; restart and operator recovery are required.", 503)
                if not self._initializing:
                    self._verify_seal()
                directory = self._state_directory()
                for suffix in ("-wal", "-shm", "-journal"):
                    self._verify_sidecar(suffix)
                descriptor = directory.open(self.path.name, os.O_RDWR)
                try:
                    info = os.fstat(descriptor)
                    expected_identity = mount_identity(descriptor)
                    if self._database_identity is not None and expected_identity != self._database_identity:
                        raise BrokerError("registry_identity_mismatch", "Registry file was substituted.", 503)
                    self._database_identity = expected_identity
                    if (
                        not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o077 or info.st_size > 512 * 1024 * 1024
                    ):
                        raise BrokerError("registry_identity_mismatch", "Registry ownership or type is unsafe.", 503)
                finally:
                    os.close(descriptor)
                marker = directory.open(self.dirty_path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    directory.verify_file(self.dirty_path.name, marker)
                    os.fsync(marker)
                finally:
                    os.close(marker)
                self._sync_directory()
                if self.connection_factory is not None:
                    connection = self.connection_factory(directory, self.path.name)
                else:
                    connection = sqlite3.connect(
                        f"file:/proc/self/fd/{directory.fd}/{self.path.name}?mode=rw",
                        uri=True, timeout=2, isolation_level=None,
                    )
                directory.revalidate()
                descriptor = directory.open(self.path.name, os.O_RDWR)
                try:
                    if mount_identity(descriptor) != expected_identity:
                        raise BrokerError("registry_identity_mismatch", "SQLite database path was substituted.", 503)
                finally:
                    os.close(descriptor)
                connection.row_factory = sqlite3.Row
                for suffix in ("-wal", "-shm", "-journal"):
                    self._verify_sidecar(suffix)
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA busy_timeout=2000")
                connection.execute("PRAGMA synchronous=FULL")
                if [tuple(row) for row in connection.execute("PRAGMA integrity_check")] != [("ok",)]:
                    raise BrokerError("registry_corrupt", "Registry integrity is inconclusive.", 503)
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise BrokerError("registry_corrupt", "Registry references are inconsistent.", 503)
                active_sidecars = {
                    suffix for suffix in ("-wal", "-shm", "-journal")
                    if self._verify_sidecar(suffix)
                }
                rejection = None
                try:
                    with connection:
                        yield connection
                except BrokerError as exc:
                    if exc.status_code == 503:
                        raise
                    if connection.in_transaction:
                        connection.rollback()
                    rejection = exc
                finally:
                    if connection.in_transaction:
                        connection.rollback()
                if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise BrokerError("registry_corrupt", "Registry references are inconsistent.", 503)
                self._identity()
                for suffix in ("-wal", "-shm", "-journal"):
                    if not self._verify_sidecar(suffix) and suffix in active_sidecars:
                        raise BrokerError("registry_journal_unexpected", "Observed active sidecar disappeared before checkpoint.", 503)
                checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if checkpoint is not None and checkpoint[0] != 0:
                    raise BrokerError("registry_checkpoint_failed", "Registry checkpoint did not complete.", 503)
                for suffix in ("-wal", "-shm", "-journal"):
                    self._verify_sidecar(suffix)
                connection.close()
                connection = None
                directory.revalidate()
                for suffix in ("-wal", "-shm", "-journal"):
                    if self._verify_sidecar(suffix):
                        raise BrokerError("registry_journal_unexpected", "Journal remains at a closed persistence boundary.", 503)
                self._seal()
                marker = directory.open(self.dirty_path.name, os.O_RDONLY | os.O_NONBLOCK)
                os.close(marker)
                os.unlink(self.dirty_path.name, dir_fd=directory.fd)
                directory.forget_file(self.dirty_path.name)
                self._sync_directory()
                if rejection is not None:
                    raise rejection
            except BrokerError as exc:
                if exc.status_code == 503 or exc.code.startswith("filesystem_"):
                    self._access_failed(exc)
                    if exc.status_code != 503:
                        raise BrokerError("registry_identity_mismatch", "Registry filesystem authority was lost.", 503) from exc
                raise
            except (OSError, sqlite3.Error) as exc:
                self._access_failed(exc)
                raise BrokerError(
                    self.failure_code or "registry_unavailable",
                    "Registry access or durability failed; operator recovery is required.",
                    503,
                ) from exc
            except BaseException:
                self.fail(RegistryTrust.RECOVERY_INCOMPLETE, "registry_access_interrupted")
                raise
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except sqlite3.Error as exc:
                        self._access_failed(exc)
                        raise

    def _access_failed(self, exc: Exception) -> None:
        code = exc.code if isinstance(exc, BrokerError) else "registry_unavailable"
        if isinstance(exc, sqlite3.DatabaseError) and not isinstance(exc, sqlite3.OperationalError):
            code = "registry_corrupt"
        state = {
            "state_storage_unverified": RegistryTrust.STORAGE_UNVERIFIED,
            "registry_corrupt": RegistryTrust.CORRUPT,
            "registry_identity_mismatch": RegistryTrust.MISMATCH,
            "registry_recovery_evidence_missing": RegistryTrust.RECOVERY_INCOMPLETE,
            "registry_journal_unexpected": RegistryTrust.RECOVERY_INCOMPLETE,
            "filesystem_identity_changed": RegistryTrust.MISMATCH,
            "filesystem_ownership_invalid": RegistryTrust.MISMATCH,
            "filesystem_file_quota_mismatch": RegistryTrust.MISMATCH,
        }.get(code, RegistryTrust.UNAVAILABLE)
        self.fail(state, code)

    def consume_request_nonce(self, nonce: str, now: int) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("DELETE FROM broker_request_nonces WHERE expires_at <= ?", (now,))
                connection.execute(
                    "INSERT INTO broker_request_nonces(nonce, expires_at) VALUES (?, ?)",
                    (nonce, now + 60),
                )
                connection.commit()
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                raise BrokerError("request_replayed", "Broker request nonce was already used.", 409) from exc
            except BaseException:
                connection.rollback()
                raise

    def authorize(
        self,
        claim: TaskClaim,
        signature: str,
        now: int | None = None,
        *,
        eligible_slot_ids: frozenset[str] | None = None,
    ) -> str:
        self.require_execution_authority()
        timestamp = int(time.time()) if now is None else now
        verify_claim(claim, signature, self.config.claim_key, timestamp)
        if (
            claim.image_digest != self.config.image_digest.removeprefix("sha256:")
            or claim.resource_profile != self.config.profile.name
            or claim.profile != self.config.profile.name
        ):
            raise BrokerError("claim_resource_mismatch", "Task claim requests an unapproved image or resource profile.", 403)
        if claim.tool_kind in TOOL_KINDS and claim.tool_kind not in self.config.allowed_tools:
            raise BrokerError("tool_not_allowed", "Task claim requests an unauthorized operation.", 403)
        request_digest = hashlib.sha256(
            f"{claim.task_id}\n{claim.operation_id}\n{claim.tool_kind}\n{claim.snapshot_digest}".encode(),
        ).hexdigest()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                # The claim must survive both the lock wait and the allocation transaction.
                timestamp = max(timestamp, int(time.time()))
                claim.validate(timestamp)
                replay = connection.execute(
                    "SELECT 1 FROM broker_operations WHERE operation_id = ? OR claim_id = ? "
                    "OR replay_nonce = ? OR request_id = ?",
                    (claim.operation_id, claim.claim_id, claim.replay_nonce, claim.request_id),
                ).fetchone()
                if replay is not None:
                    raise BrokerError("operation_replayed", "Task operation identity was already used.", 409)
                task = connection.execute(
                    "SELECT * FROM broker_tasks WHERE task_id = ?", (claim.task_id,),
                ).fetchone()
                if claim.tool_kind == "prepare":
                    if task is not None:
                        raise BrokerError("task_exists", "Task identity is already registered.", 409)
                    configured_ids = tuple(
                        slot.slot_id for slot in self.config.quota_slots
                        if eligible_slot_ids is None or slot.slot_id in eligible_slot_ids
                    )
                    if not configured_ids:
                        raise BrokerError(
                            "workspace_quota_unverified",
                            "No pre-provisioned Broker quota slots are configured.",
                            503,
                        )
                    marks = ",".join("?" for _ in configured_ids)
                    slot = connection.execute(
                        f"SELECT s.* FROM broker_slots s WHERE s.state = 'free' "
                        f"AND s.slot_id IN ({marks}) AND NOT EXISTS ("
                        "SELECT 1 FROM broker_tasks t JOIN broker_operations o ON o.task_id = t.task_id "
                        "WHERE t.slot_id = s.slot_id AND o.state IN ('claimed', 'running', 'uncertain')) "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM broker_tasks t JOIN broker_reconciliation_requests r ON r.task_id = t.task_id "
                        "WHERE t.slot_id = s.slot_id AND r.evidence_json IS NULL) "
                        "ORDER BY s.slot_id LIMIT 1",
                        configured_ids,
                    ).fetchone()
                    if slot is None:
                        raise BrokerError(
                            "quota_slot_pool_exhausted",
                            "No verified Broker quota slot is available.",
                            409,
                        )
                    configured = next(item for item in self.config.quota_slots if item.slot_id == slot["slot_id"])
                    if any(slot[column] != value for column, value in (
                        ("path", str(configured.path)),
                        ("filesystem_uuid", configured.filesystem_uuid),
                        ("project_id", configured.project_id),
                        ("byte_limit", configured.byte_limit),
                        ("inode_limit", configured.inode_limit),
                    )):
                        raise BrokerError(
                            "workspace_slot_mismatch",
                            "Durable quota slot inventory differs from operator configuration.",
                            503,
                        )
                    owner_token_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
                    claimed = connection.execute(
                        "UPDATE broker_slots SET state = 'allocated', task_id = ?, allocation_id = ?, "
                        "owner_token_hash = ?, release_evidence = NULL, updated_at = ? "
                        "WHERE slot_id = ? AND state = 'free'",
                        (
                            claim.task_id, claim.allocation_id, owner_token_hash,
                            timestamp, slot["slot_id"],
                        ),
                    )
                    if claimed.rowcount != 1:
                        raise BrokerError(
                            "quota_slot_pool_exhausted",
                            "Quota slot ownership changed during allocation.",
                            409,
                        )
                    connection.execute(
                        "INSERT INTO broker_tasks(task_id, project_id, snapshot_id, snapshot_digest, allocation_id, "
                        "target_id, profile, image_digest, plan_digest, policy_decision_id, policy_version, "
                        "approval_id, slot_id, slot_owner_token_hash, lease_generation, fencing_token_hash, "
                        "state, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'preparing', ?, ?)",
                        (
                            claim.task_id, claim.project_id, claim.snapshot_id, claim.snapshot_digest,
                            claim.allocation_id,
                            claim.target_id, claim.profile, claim.image_digest, claim.plan_digest,
                            claim.policy_decision_id, claim.policy_version, claim.approval_id,
                            slot["slot_id"], owner_token_hash,
                            claim.lease_generation,
                            hashlib.sha256(claim.fencing_token.encode()).hexdigest(), timestamp, timestamp,
                        ),
                    )
                else:
                    self._validate_task(task, claim)
                    self._require_operation_custody(connection, claim.task_id, claim.operation_id, claim.tool_kind)
                connection.execute(
                    "INSERT INTO broker_operations(operation_id, claim_id, replay_nonce, request_id, "
                    "task_id, kind, state, request_digest, claim_json, claim_signature, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'claimed', ?, ?, ?, ?, ?)",
                    (
                        claim.operation_id, claim.claim_id, claim.replay_nonce,
                        claim.request_id, claim.task_id, claim.tool_kind,
                        request_digest, json.dumps(claim.to_dict(), sort_keys=True, separators=(",", ":")),
                        signature, timestamp, timestamp,
                    ),
                )
                timestamp = max(timestamp, int(time.time()))
                claim.validate(timestamp)
                connection.commit()
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                raise BrokerError("operation_replayed", "Task operation identity was already used.", 409) from exc
            except BaseException:
                connection.rollback()
                raise
        return request_digest

    def begin_operation(self, operation_id: str) -> None:
        self.require_execution_authority()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                operation = connection.execute(
                    "SELECT task_id, kind, state FROM broker_operations WHERE operation_id = ?",
                    (operation_id,),
                ).fetchone()
                if operation is None or operation["state"] != "claimed":
                    raise BrokerError("operation_state_invalid", "Operation is not claimable for dispatch.", 409)
                self._require_operation_custody(
                    connection, operation["task_id"], operation_id, operation["kind"],
                )
                cursor = connection.execute(
                    "UPDATE broker_operations SET state = 'running', updated_at = ? "
                    "WHERE operation_id = ? AND state = 'claimed'",
                    (int(time.time()), operation_id),
                )
                if cursor.rowcount != 1:
                    raise BrokerError("operation_state_invalid", "Operation is not claimable for dispatch.", 409)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    @staticmethod
    def _insert_uncertain_custody(
        connection: sqlite3.Connection, task_id: str, kind: str, now: int,
    ) -> None:
        if connection.execute(
            "SELECT 1 FROM broker_operations WHERE task_id = ? AND kind = ? AND state = 'uncertain' LIMIT 1",
            (task_id, kind),
        ).fetchone() is not None:
            return
        operation_id, claim_id, nonce, request_id = (secrets.token_hex(16) for _ in range(4))
        connection.execute(
            "INSERT INTO broker_operations(operation_id, claim_id, replay_nonce, request_id, "
            "task_id, kind, state, request_digest, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'uncertain', ?, ?, ?)",
            (
                operation_id, claim_id, nonce, request_id, task_id, kind,
                hashlib.sha256(f"{kind}:{task_id}:{operation_id}".encode()).hexdigest(), now, now,
            ),
        )

    @classmethod
    def _fence_pending_slot_release(cls, connection: sqlite3.Connection, task_id: str, now: int) -> None:
        if connection.execute(
            "SELECT 1 FROM broker_slots WHERE task_id = ? AND state = 'release_pending' LIMIT 1",
            (task_id,),
        ).fetchone() is not None:
            cls._insert_uncertain_custody(connection, task_id, "release_recovery", now)

    @staticmethod
    def _slot_has_other_custody(connection: sqlite3.Connection, slot_id: str, task_id: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM broker_tasks t WHERE t.slot_id = ? AND t.task_id != ? AND ("
            "EXISTS (SELECT 1 FROM broker_operations o WHERE o.task_id = t.task_id "
            "AND o.state IN ('claimed', 'running', 'uncertain')) OR "
            "EXISTS (SELECT 1 FROM broker_reconciliation_requests r WHERE r.task_id = t.task_id "
            "AND r.evidence_json IS NULL)) LIMIT 1",
            (slot_id, task_id),
        ).fetchone() is not None

    def require_running_operation_custody(self, task_id: str, operation_id: str) -> None:
        self.require_execution_authority()
        with self.connect() as connection:
            task = connection.execute(
                "SELECT state, slot_id, allocation_id, slot_owner_token_hash "
                "FROM broker_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            operation = connection.execute(
                "SELECT task_id, kind, state FROM broker_operations WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            slot = None if task is None or not task["slot_id"] else connection.execute(
                "SELECT state, task_id, allocation_id, owner_token_hash FROM broker_slots WHERE slot_id = ?",
                (task["slot_id"],),
            ).fetchone()
            if (
                task is None or operation is None
                or operation["task_id"] != task_id or operation["state"] != "running"
                or operation["kind"] not in {"cancel", "terminate", "remove", "complete"}
                or task["state"] == "uncertain"
                or slot is None or slot["state"] not in {"allocated", "release_pending"}
                or slot["task_id"] != task_id or slot["allocation_id"] != task["allocation_id"]
                or not isinstance(slot["owner_token_hash"], str) or not slot["owner_token_hash"]
                or not isinstance(task["slot_owner_token_hash"], str) or not task["slot_owner_token_hash"]
                or not hmac.compare_digest(slot["owner_token_hash"], task["slot_owner_token_hash"])
                or self._has_other_unresolved_operation(connection, task_id, operation_id)
                or self._slot_has_other_custody(connection, task["slot_id"], task_id)
                or connection.execute(
                    "SELECT 1 FROM broker_reconciliation_requests WHERE task_id = ? "
                    "AND evidence_json IS NULL LIMIT 1", (task_id,),
                ).fetchone() is not None
            ):
                raise BrokerError(
                    "worker_custody_unresolved", "Running operation custody is no longer current.", 409,
                )

    def require_reconciliation_custody(self, request: ReconciliationRequest) -> None:
        self._require_ownership_authority()
        if not isinstance(request, ReconciliationRequest) or request.mode != "remove":
            raise BrokerError("reconciliation_fenced", "Reconciliation authority was superseded.", 409)
        with self.connect() as connection:
            request.validate(int(time.time()))
            recorded = connection.execute(
                "SELECT task_id, allocation_id, mode, lease_generation, request_digest, evidence_json "
                "FROM broker_reconciliation_requests WHERE request_id = ?",
                (request.request_id,),
            ).fetchone()
            task = connection.execute(
                "SELECT state, slot_id, allocation_id, slot_owner_token_hash, fencing_token_hash "
                "FROM broker_tasks WHERE task_id = ?", (request.task_id,),
            ).fetchone()
            slot = None if task is None or not task["slot_id"] else connection.execute(
                "SELECT state, task_id, allocation_id, owner_token_hash FROM broker_slots WHERE slot_id = ?",
                (task["slot_id"],),
            ).fetchone()
            if (
                recorded is None or recorded["evidence_json"] is not None
                or (recorded["task_id"], recorded["allocation_id"], recorded["mode"],
                    recorded["lease_generation"]) != (
                        request.task_id, request.allocation_id, request.mode, request.lease_generation,
                    )
                or not isinstance(recorded["request_digest"], str)
                or not hmac.compare_digest(recorded["request_digest"], request.digest())
                or task is None or task["state"] not in {"cleaning_up", "removed"}
                or task["allocation_id"] != request.allocation_id
                or not isinstance(task["fencing_token_hash"], str)
                or not hmac.compare_digest(task["fencing_token_hash"], reconciliation_fence(request.request_id))
                or slot is None or slot["state"] not in {"allocated", "quarantined"}
                or slot["task_id"] != request.task_id or slot["allocation_id"] != request.allocation_id
                or not isinstance(slot["owner_token_hash"], str) or not slot["owner_token_hash"]
                or not isinstance(task["slot_owner_token_hash"], str) or not task["slot_owner_token_hash"]
                or not hmac.compare_digest(slot["owner_token_hash"], task["slot_owner_token_hash"])
                or connection.execute(
                    "SELECT 1 FROM broker_operations WHERE task_id = ? "
                    "AND state IN ('claimed', 'running', 'uncertain') LIMIT 1", (request.task_id,),
                ).fetchone() is not None
                or self._slot_has_other_custody(connection, task["slot_id"], request.task_id)
            ):
                raise BrokerError(
                    "reconciliation_fenced", "Reconciliation custody is no longer current.", 409,
                )

    def begin_containment(self, task_id: str, *, allow_removed: bool = False) -> str:
        operation_id, claim_id, nonce, request_id = (
            secrets.token_hex(16) for _ in range(4)
        )
        reassigned = False
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                task = connection.execute(
                    "SELECT t.state, t.slot_id, s.state AS slot_state, s.task_id AS slot_task_id, "
                    "c.container_id, c.lifecycle_state "
                    "FROM broker_tasks t LEFT JOIN broker_slots s ON s.slot_id = t.slot_id "
                    "JOIN broker_containers c ON c.task_id = t.task_id WHERE t.task_id = ?",
                    (task_id,),
                ).fetchone()
                pending = connection.execute(
                    "SELECT 1 FROM broker_reconciliation_requests WHERE task_id = ? "
                    "AND evidence_json IS NULL LIMIT 1",
                    (task_id,),
                ).fetchone()
                if (
                    task is not None and task["state"] == "removed" and allow_removed
                    and task["slot_task_id"] not in {None, task_id}
                ):
                    now = int(time.time())
                    self._insert_uncertain_custody(connection, task_id, "slot_recovery", now)
                    self._insert_uncertain_custody(connection, task["slot_task_id"], "slot_recovery", now)
                    connection.execute(
                        "UPDATE broker_operations SET state = 'uncertain', updated_at = ? "
                        "WHERE task_id = ? AND state IN ('claimed', 'running')",
                        (now, task["slot_task_id"]),
                    )
                    connection.execute(
                        "UPDATE broker_tasks SET state = 'uncertain', updated_at = ? "
                        "WHERE task_id = ? AND state != 'removed'",
                        (now, task["slot_task_id"]),
                    )
                    connection.execute(
                        "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                        "WHERE slot_id = ? AND task_id = ? AND state != 'free'",
                        (now, task["slot_id"], task["slot_task_id"]),
                    )
                    connection.commit()
                    reassigned = True
                elif (
                    task is None or task["slot_id"] is None or task["slot_state"] is None
                    or not task["container_id"]
                    or (
                        task["state"] == "removed"
                        and (
                            not allow_removed or task["lifecycle_state"] != "removed"
                            or task["slot_state"] == "release_pending"
                            or (task["slot_state"] == "free" and task["slot_task_id"] is not None)
                            or (task["slot_state"] != "free" and task["slot_task_id"] != task_id)
                        )
                    )
                    or (
                        task["state"] != "removed"
                        and (
                            task["slot_state"] == "free" or task["slot_task_id"] != task_id
                            or task["lifecycle_state"] == "removed"
                        )
                    )
                    or pending is not None
                    or self._has_other_unresolved_operation(connection, task_id, operation_id)
                    or self._slot_has_other_custody(connection, task["slot_id"], task_id)
                ):
                    raise BrokerError(
                        "worker_custody_unresolved",
                        "Container containment cannot establish exclusive worker custody.",
                        409,
                    )
                else:
                    now = int(time.time())
                    connection.execute(
                        "INSERT INTO broker_operations(operation_id, claim_id, replay_nonce, request_id, "
                        "task_id, kind, state, request_digest, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, 'containment', 'running', ?, ?, ?)",
                        (
                            operation_id, claim_id, nonce, request_id, task_id,
                            hashlib.sha256(f"containment:{task_id}:{operation_id}".encode()).hexdigest(),
                            now, now,
                        ),
                    )
                    connection.commit()
            except BaseException:
                connection.rollback()
                raise
        if reassigned:
            raise BrokerError(
                "worker_custody_unresolved",
                "The previous task's quota slot was reassigned before verification.",
                409,
            )
        return operation_id

    @staticmethod
    def _has_other_unresolved_operation(
        connection: sqlite3.Connection, task_id: str, operation_id: str,
    ) -> bool:
        return connection.execute(
            "SELECT 1 FROM broker_operations WHERE task_id = ? AND operation_id != ? "
            "AND state IN ('claimed', 'running', 'uncertain') LIMIT 1",
            (task_id, operation_id),
        ).fetchone() is not None

    @classmethod
    def _require_operation_custody(
        cls, connection: sqlite3.Connection, task_id: str, operation_id: str, kind: str,
    ) -> None:
        if kind not in {"cancel", "terminate"} and cls._has_other_unresolved_operation(
            connection, task_id, operation_id,
        ):
            raise BrokerError(
                "worker_custody_unresolved",
                "Another task operation has unresolved custody; only containment is allowed.",
                409,
            )

    @staticmethod
    def _validate_task(task: sqlite3.Row | None, claim: TaskClaim) -> None:
        if task is None:
            raise BrokerError("task_not_registered", "Task identity is not registered.", 404)
        if any(task[name] != value for name, value in (
            ("project_id", claim.project_id), ("snapshot_id", claim.snapshot_id),
            ("snapshot_digest", claim.snapshot_digest), ("target_id", claim.target_id),
            ("allocation_id", claim.allocation_id),
            ("profile", claim.profile), ("image_digest", claim.image_digest),
            ("plan_digest", claim.plan_digest), ("policy_decision_id", claim.policy_decision_id),
            ("policy_version", claim.policy_version), ("approval_id", claim.approval_id),
        )):
            raise BrokerError("task_binding_mismatch", "Task claim does not match its registered immutable identity.", 403)
        if claim.lease_generation < task["lease_generation"]:
            raise BrokerError("stale_fence", "Task claim lease generation is stale.", 409)
        if claim.lease_generation > task["lease_generation"]:
            raise BrokerError("fence_update_required", "A new fencing generation requires an explicit registered transfer.", 409)
        if claim.fencing_token.startswith(RECONCILIATION_FENCE_PREFIX):
            raise BrokerError("stale_fence", "Task fencing identity is invalid.", 409)
        actual = hashlib.sha256(claim.fencing_token.encode()).hexdigest()
        if not hmac.compare_digest(actual, task["fencing_token_hash"]):
            raise BrokerError("stale_fence", "Task fencing identity is invalid.", 409)

    def transition(self, task_id: str, state: str, now: int | None = None) -> None:
        timestamp = int(time.time()) if now is None else now
        if state not in TASK_STATES:
            raise ValueError("Unknown Broker task state")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute("SELECT state FROM broker_tasks WHERE task_id = ?", (task_id,)).fetchone()
                if row is None:
                    raise BrokerError("task_not_found", "Task identity was not found.", 404)
                if state not in _TRANSITIONS[row["state"]]:
                    raise BrokerError("task_transition_invalid", "Broker task state transition is invalid.", 409)
                connection.execute(
                    "UPDATE broker_tasks SET state = ?, updated_at = ? WHERE task_id = ?",
                    (state, timestamp, task_id),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def reserve_container(self, task_id: str, allocation_id: str, now: int | None = None) -> None:
        self.require_execution_authority()
        timestamp = int(time.time()) if now is None else now
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM broker_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if (
                row is None or row["state"] != "ready"
                or row["allocation_id"] != allocation_id
            ):
                connection.rollback()
                raise BrokerError("task_state_invalid", "Task is not ready to start.", 409)
            if not row["slot_id"] or row["slot_owner_token_hash"] is None:
                connection.rollback()
                raise BrokerError(
                    "workspace_slot_missing",
                    "Task has no durable quota-slot assignment.",
                    409,
                )
            slot = connection.execute(
                "SELECT state, task_id, allocation_id, owner_token_hash FROM broker_slots WHERE slot_id = ?",
                (row["slot_id"],),
            ).fetchone()
            if (
                slot is None or slot["state"] != "allocated"
                or slot["task_id"] != task_id or slot["allocation_id"] != allocation_id
                or not hmac.compare_digest(slot["owner_token_hash"] or "", row["slot_owner_token_hash"])
            ):
                connection.rollback()
                raise BrokerError("workspace_slot_mismatch", "Task quota-slot ownership is not verified.", 409)
            active = connection.execute(
                "SELECT count(*) FROM broker_containers c JOIN broker_tasks t USING(task_id) "
                "WHERE c.lifecycle_state != 'removed' AND t.state != 'removed'",
            ).fetchone()[0]
            if active >= self.config.max_active_tasks:
                connection.rollback()
                raise BrokerError(
                    "active_task_limit",
                    "Broker active task limit has been reached.",
                    409,
                )
            try:
                connection.execute(
                    "INSERT INTO broker_containers(task_id, allocation_id, container_id, image_digest, "
                    "snapshot_digest, resource_profile, created_at, lifecycle_state) "
                    "VALUES (?, ?, NULL, ?, ?, ?, ?, 'allocating')",
                    (
                        task_id, allocation_id, row["image_digest"],
                        row["snapshot_digest"], row["profile"], timestamp,
                    ),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    @staticmethod
    def _require_container_id(container_id: str) -> None:
        if (
            not isinstance(container_id, str) or not container_id or len(container_id) > 128
            or any(ch not in "0123456789abcdef" for ch in container_id)
        ):
            raise BrokerError("runtime_response_invalid", "Podman returned an invalid container identity.", 502)

    def bind_container(self, task_id: str, allocation_id: str, container_id: str) -> None:
        self._require_container_id(container_id)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_containers SET container_id = ?, lifecycle_state = 'owned' "
                "WHERE task_id = ? AND allocation_id = ? AND lifecycle_state = 'allocating' "
                "AND container_id IS NULL",
                (container_id, task_id, allocation_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("container_ownership_invalid", "Container allocation is not registered.", 409)

    def bind_quarantined_container(self, task_id: str, allocation_id: str, container_id: str) -> None:
        self._require_container_id(container_id)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_containers SET container_id = ?, lifecycle_state = 'quarantined' "
                "WHERE task_id = ? AND allocation_id = ? AND lifecycle_state IN ('allocating', 'quarantined') "
                "AND container_id IS NULL",
                (container_id, task_id, allocation_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("container_ownership_invalid", "Container allocation is not registered.", 409)

    def owned_container(self, task_id: str) -> sqlite3.Row:
        row = self.container_record(task_id)
        if row is None or row["lifecycle_state"] not in {"owned", "terminated"} or row["container_id"] is None:
            raise BrokerError("container_quarantined", "Task container ownership is not currently verified.", 409)
        return row

    def container_record(self, task_id: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT c.*, t.project_id, t.snapshot_id, t.state AS task_state, "
                "t.allocation_id AS task_allocation_id, t.image_digest AS task_image_digest, "
                "t.snapshot_digest AS task_snapshot_digest, t.profile AS task_profile "
                "FROM broker_containers c "
                "JOIN broker_tasks t ON t.task_id = c.task_id WHERE c.task_id = ?",
                (task_id,),
            ).fetchone()

    def container_records(self) -> tuple[sqlite3.Row, ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT c.*, t.project_id, t.snapshot_id, t.state AS task_state, "
                "t.allocation_id AS task_allocation_id, t.image_digest AS task_image_digest, "
                "t.snapshot_digest AS task_snapshot_digest, t.profile AS task_profile "
                "FROM broker_containers c JOIN broker_tasks t USING(task_id) "
                "ORDER BY c.created_at, c.task_id",
            ).fetchall()
        return tuple(rows)

    def record_reconciliation(
        self,
        task_id: str,
        lifecycle_state: str,
        evidence: str,
    ) -> None:
        if lifecycle_state not in {"owned", "terminated", "quarantined", "removed"}:
            raise ValueError("Invalid reconciled container state")
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_containers SET lifecycle_state = ?, "
                "reconciliation_evidence = ? WHERE task_id = ?",
                (lifecycle_state, evidence, task_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("container_not_owned", "No private container ownership record exists.", 404)

    def complete_operation(self, operation_id: str, state: str, result_json: str | None = None) -> None:
        if state not in {"completed", "failed_before_effects", "uncertain"}:
            raise ValueError("Invalid Broker operation terminal state")
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_operations SET state = ?, result_json = ?, updated_at = ? "
                "WHERE operation_id = ? AND state IN ('claimed', 'running')",
                (state, result_json, int(time.time()), operation_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("operation_state_invalid", "Operation is not in a claimable state.", 409)

    def uncertain_operations(self) -> tuple[sqlite3.Row, ...]:
        with self.connect() as connection:
            return tuple(connection.execute(
                "SELECT * FROM broker_operations WHERE state = 'uncertain' "
                "ORDER BY updated_at, operation_id",
            ).fetchall())

    def task(self, task_id: str) -> sqlite3.Row:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM broker_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise BrokerError("task_not_found", "Task identity was not found.", 404)
        return row

    def slot_inventory_matches(self, slot: object) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM broker_slots WHERE slot_id = ?", (slot.slot_id,),
            ).fetchone()
        return row is not None and all(row[name] == value for name, value in (
            ("path", str(slot.path)),
            ("filesystem_uuid", slot.filesystem_uuid),
            ("project_id", slot.project_id),
            ("byte_limit", slot.byte_limit),
            ("inode_limit", slot.inode_limit),
        ))

    def storage_role_inventory_matches(self, role: object, generation: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM broker_storage_roles WHERE role_id = ?", (role.role_id,),
            ).fetchone()
        return row is not None and all(row[name] == value for name, value in (
            ("kind", role.kind),
            ("path", str(role.path)),
            ("mount_path", str(role.mount_path)),
            ("filesystem_uuid", role.filesystem_uuid),
            ("project_id", role.project_id),
            ("byte_limit", role.byte_limit),
            ("inode_limit", role.inode_limit),
            ("owner_uid", role.owner_uid),
            ("owner_gid", role.owner_gid),
            ("policy_generation", generation),
        ))

    def storage_role_configurations(self) -> tuple[sqlite3.Row, ...]:
        with self.connect() as connection:
            return tuple(connection.execute(
                "SELECT * FROM broker_storage_roles ORDER BY role_id",
            ).fetchall())

    def unassigned_legacy_tasks(self) -> tuple[str, ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT task_id FROM broker_tasks WHERE slot_id IS NULL AND state != 'removed'",
            ).fetchall()
        return tuple(row["task_id"] for row in rows)

    def task_slot(self, task_id: str, *, allow_quarantined: bool = False) -> dict[str, object]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT s.*, t.slot_id AS task_slot_id, "
                "t.slot_owner_token_hash AS task_owner_hash, "
                "t.allocation_id AS task_allocation_id "
                "FROM broker_tasks t JOIN broker_slots s ON s.slot_id = t.slot_id "
                "WHERE t.task_id = ?",
                (task_id,),
            ).fetchone()
        allowed_states = {"allocated", "release_pending"}
        if allow_quarantined:
            allowed_states.add("quarantined")
        if (
            row is None or row["state"] not in allowed_states
            or row["task_id"] != task_id
            or row["allocation_id"] != row["task_allocation_id"]
            or row["task_slot_id"] != row["slot_id"]
            or not row["owner_token_hash"]
            or not hmac.compare_digest(row["owner_token_hash"], row["task_owner_hash"] or "")
        ):
            raise BrokerError(
                "workspace_slot_mismatch",
                "Durable task-to-quota-slot ownership is unavailable or quarantined.",
                409,
            )
        return dict(row)

    def quarantine_slot(self, task_id: str) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = int(time.time())
                self._fence_pending_slot_release(connection, task_id, now)
                connection.execute(
                    "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                    "WHERE task_id = ? AND state != 'free'",
                    (now, task_id),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def quarantine_all_for_storage_loss(self, reason: str) -> tuple[str, ...]:
        if not reason or len(reason) > 128:
            raise BrokerError("storage_failure_invalid", "Storage failure reason is invalid.", 500)
        now = int(time.time())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                tasks = tuple(row["task_id"] for row in connection.execute(
                    "SELECT task_id FROM broker_slots WHERE task_id IS NOT NULL "
                    "AND state != 'free' ORDER BY task_id",
                ).fetchall())
                for task_id in tasks:
                    self._fence_pending_slot_release(connection, task_id, now)
                connection.execute(
                    "UPDATE broker_operations SET state = 'uncertain', updated_at = ? "
                    "WHERE state IN ('claimed', 'running') AND task_id IN "
                    "(SELECT task_id FROM broker_slots WHERE task_id IS NOT NULL AND state != 'free')",
                    (now,),
                )
                connection.execute(
                    "UPDATE broker_tasks SET state = 'uncertain', updated_at = ? "
                    "WHERE task_id IN (SELECT task_id FROM broker_slots "
                    "WHERE task_id IS NOT NULL AND state != 'free') AND state != 'removed'",
                    (now,),
                )
                connection.execute(
                    "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                    "WHERE task_id IS NOT NULL AND state != 'free'",
                    (now,),
                )
                for task_id in tasks:
                    connection.execute(
                        "UPDATE broker_containers SET "
                        "lifecycle_state = CASE "
                        "WHEN lifecycle_state IN ('removed', 'terminated') THEN lifecycle_state "
                        "ELSE 'quarantined' END, "
                        "reconciliation_evidence = CASE "
                        "WHEN lifecycle_state IN ('removed', 'terminated') THEN reconciliation_evidence "
                        "ELSE ? END WHERE task_id = ?",
                        (f"storage_assurance_lost:{reason}:{now}", task_id),
                    )
                connection.commit()
                return tasks
            except BaseException:
                connection.rollback()
                raise

    def has_quarantined_slots(self) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM broker_slots WHERE state = 'quarantined' LIMIT 1",
            ).fetchone() is not None

    def has_pending_slot_releases(self) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM broker_slots WHERE state = 'release_pending' LIMIT 1",
            ).fetchone() is not None

    def slot_configurations(self) -> tuple[sqlite3.Row, ...]:
        with self.connect() as connection:
            return tuple(connection.execute(
                "SELECT * FROM broker_slots ORDER BY slot_id",
            ).fetchall())

    def mark_slot_release_pending(self, task_id: str, operation_id: str, evidence: str) -> None:
        self.require_execution_authority()
        if not evidence or len(evidence) > 4096:
            raise BrokerError("slot_release_evidence_invalid", "Quota-slot release evidence is invalid.", 500)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                task = connection.execute(
                    "SELECT state, slot_id FROM broker_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
                if task is None or task["state"] != "removed" or not task["slot_id"]:
                    raise BrokerError("slot_release_refused", "Task is not safely terminal for quota-slot release.", 409)
                if self._slot_has_other_custody(connection, task["slot_id"], task_id):
                    raise BrokerError("worker_custody_unresolved", "Quota-slot custody is unresolved.", 409)
                container = connection.execute(
                    "SELECT lifecycle_state FROM broker_containers WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if container is not None and container["lifecycle_state"] != "removed":
                    raise BrokerError("slot_release_refused", "Task container removal is not durably verified.", 409)
                unresolved = connection.execute(
                    "SELECT operation_id, kind, state FROM broker_operations WHERE task_id = ? "
                    "AND state IN ('claimed', 'running', 'uncertain')",
                    (task_id,),
                ).fetchall()
                if (
                    len(unresolved) == 1
                    and unresolved[0]["operation_id"] == operation_id
                    and unresolved[0]["kind"] in {"remove", "cancel"}
                    and unresolved[0]["state"] == "running"
                    and (container is None or unresolved[0]["kind"] == "remove")
                ):
                    cursor = connection.execute(
                        "UPDATE broker_slots SET state = 'release_pending', release_evidence = ?, updated_at = ? "
                        "WHERE slot_id = ? AND task_id = ? AND state = 'allocated'",
                        (evidence, int(time.time()), task["slot_id"], task_id),
                    )
                    if cursor.rowcount != 1:
                        raise BrokerError("slot_release_refused", "Quota-slot ownership changed during cleanup.", 409)
                else:
                    raise BrokerError("slot_release_refused", "Task has unresolved operation provenance.", 409)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def release_slot(
        self, task_id: str, evidence: str, *,
        operation_id: str | None = None, result_json: str | None = None, deadline: int | None = None,
    ) -> None:
        self.require_execution_authority()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if type(deadline) is not int or deadline <= int(time.time()):
                    raise BrokerError("claim_invalid", "Claim expired before slot release.", 409)
                task = connection.execute(
                    "SELECT state, slot_id FROM broker_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
                slot = connection.execute(
                    "SELECT * FROM broker_slots WHERE task_id = ?", (task_id,),
                ).fetchone()
                unresolved = connection.execute(
                    "SELECT operation_id, kind, state FROM broker_operations WHERE task_id = ? "
                    "AND state IN ('claimed', 'running', 'uncertain')",
                    (task_id,),
                ).fetchall()
                pending_reconciliation = connection.execute(
                    "SELECT 1 FROM broker_reconciliation_requests WHERE task_id = ? "
                    "AND evidence_json IS NULL LIMIT 1",
                    (task_id,),
                ).fetchone()
                container = connection.execute(
                    "SELECT lifecycle_state FROM broker_containers WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if (
                    task is None or task["state"] != "removed"
                    or slot is None or slot["state"] != "release_pending"
                    or slot["slot_id"] != task["slot_id"]
                    or len(unresolved) != 1
                    or unresolved[0]["operation_id"] != operation_id
                    or unresolved[0]["kind"] not in {"cancel", "remove"}
                    or unresolved[0]["state"] != "running"
                    or pending_reconciliation is not None
                    or (task["slot_id"] and self._slot_has_other_custody(connection, task["slot_id"], task_id))
                    or (container is not None and container["lifecycle_state"] != "removed")
                    or not evidence or len(evidence) > 4096
                    or not isinstance(result_json, str) or not result_json or len(result_json) > 8192
                ):
                    raise BrokerError("slot_release_refused", "Quota slot is not safe to return to the free pool.", 409)
                connection.execute(
                    "UPDATE broker_operations SET state = 'completed', result_json = ?, updated_at = ? "
                    "WHERE operation_id = ? AND state = 'running'",
                    (result_json, int(time.time()), operation_id),
                )
                connection.execute(
                    "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, "
                    "owner_token_hash = NULL, release_evidence = ?, updated_at = ? "
                    "WHERE slot_id = ? AND state = 'release_pending'",
                    (evidence, int(time.time()), task["slot_id"]),
                )
                if deadline <= int(time.time()):
                    raise BrokerError("claim_invalid", "Claim expired before slot release.", 409)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def pending_slot_releases(self) -> tuple[sqlite3.Row, ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT s.*, t.state AS task_state FROM broker_slots s "
                "JOIN broker_tasks t ON t.task_id = s.task_id "
                "WHERE s.state = 'release_pending' ORDER BY s.updated_at, s.slot_id",
            ).fetchall()
        return tuple(rows)

    def finish_incomplete_preparation(self, task_id: str, state: str) -> None:
        """Fence a preparing/ready task and quarantine its slot in one transaction.

        Guarded states ensure a concurrent lifecycle transition is not rolled
        back to preparation.
        """
        if state not in {"failed", "uncertain"}:
            raise ValueError("Invalid incomplete-preparation state")
        now = int(time.time())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                task = connection.execute(
                    "SELECT state FROM broker_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
                if task is None:
                    raise BrokerError("task_not_found", "Task identity was not found.", 404)
                connection.execute(
                    "UPDATE broker_tasks SET state = ?, updated_at = ? "
                    "WHERE task_id = ? AND state IN ('preparing', 'ready')",
                    (state, now, task_id),
                )
                if task["state"] != "removed":
                    self._fence_pending_slot_release(connection, task_id, now)
                    connection.execute(
                        "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                        "WHERE task_id = ? AND state != 'free'",
                        (now, task_id),
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def task_has_unresolved_operations(self, task_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM broker_operations WHERE task_id = ? "
                "AND state IN ('claimed', 'running', 'uncertain') LIMIT 1",
                (task_id,),
            ).fetchone() is not None

    def task_has_other_unresolved_operations(self, task_id: str, operation_id: str) -> bool:
        with self.connect() as connection:
            return self._has_other_unresolved_operation(connection, task_id, operation_id)

    def mark_container(self, task_id: str, state: str, *, termination: str | None = None,
                       cleanup: str | None = None) -> None:
        if state not in {"owned", "quarantined", "terminated", "removed"}:
            raise ValueError("Invalid container ownership state")
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_containers SET lifecycle_state = ?, "
                "termination_evidence = coalesce(?, termination_evidence), "
                "cleanup_evidence = coalesce(?, cleanup_evidence) WHERE task_id = ?",
                (state, termination, cleanup, task_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("container_not_owned", "No private container ownership record exists.", 404)

    # -- Phase 13F-D exact-allocation reconciliation ---------------------------------------

    def _require_ownership_authority(self) -> None:
        # Reconciliation is the operator path out of ``recovery_incomplete``; every other latched
        # failure (corruption, identity mismatch, storage loss) keeps ownership untrusted.
        if self.failure_code not in {None, "recovery_incomplete"} or self.trust not in {
            RegistryTrust.RECOVERABLE, RegistryTrust.RECOVERY_INCOMPLETE, RegistryTrust.COMPLETE,
        }:
            raise BrokerError(
                "registry_unavailable",
                "Registry ownership authority is not trusted for reconciliation.",
                503,
            )

    @staticmethod
    def _reconciliation_view(connection: sqlite3.Connection, task_id: str) -> dict[str, object]:
        task = connection.execute("SELECT * FROM broker_tasks WHERE task_id = ?", (task_id,)).fetchone()
        container = connection.execute(
            "SELECT * FROM broker_containers WHERE task_id = ?", (task_id,),
        ).fetchone()
        slot = None
        if task is not None and task["slot_id"]:
            slot = connection.execute(
                "SELECT state, task_id, allocation_id, owner_token_hash FROM broker_slots WHERE slot_id = ?",
                (task["slot_id"],),
            ).fetchone()
        operations = connection.execute(
            "SELECT operation_id, claim_id, kind, state FROM broker_operations WHERE task_id = ? "
            "ORDER BY created_at, operation_id",
            (task_id,),
        ).fetchall()
        slot_state = None
        if task is not None and slot is not None:
            if slot["task_id"] == task_id:
                owned_slot = (
                    slot["allocation_id"] == task["allocation_id"]
                    and slot["owner_token_hash"] is not None
                    and hmac.compare_digest(slot["owner_token_hash"], task["slot_owner_token_hash"] or "")
                )
                # A slot row naming this task with a different allocation or owner is never "released".
                slot_state = slot["state"] if owned_slot else None
            else:
                slot_state = "released"
        return {
            "task": None if task is None else dict(task),
            "container": None if container is None else dict(container),
            "slot_state": slot_state,
            "operations": [dict(row) for row in operations],
        }

    def reconciliation_view(self, task_id: str) -> dict[str, object]:
        with self.connect() as connection:
            return self._reconciliation_view(connection, task_id)

    def begin_reconciliation(
        self, request: dict[str, object], signature: str, now: int,
    ) -> dict[str, object]:
        """Consume a verified request once and fence the exact allocation before any inspection.

        The new generation and fencing hash make every previously issued claim stale. In ``remove``
        mode the task moves to ``cleaning_up`` and its slot is quarantined in the same transaction.
        """
        self._require_ownership_authority()
        # The caller's clock may be stale (lock waits, RPC); never accept a request past its deadline.
        now = max(int(now), int(time.time()))
        parsed = ReconciliationRequest.from_dict(request)
        verify_reconciliation_request(parsed, signature, self.config.claim_key, now)
        request = parsed.to_dict()
        request_digest = parsed.digest()
        task_id = request["task_id"]
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = max(now, int(time.time()))
                parsed.validate(now)
                try:
                    connection.execute(
                        "INSERT INTO broker_reconciliation_requests(request_id, task_id, allocation_id, "
                        "mode, lease_generation, request_digest, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            request["request_id"], task_id, request["allocation_id"], request["mode"],
                            request["lease_generation"], request_digest, now,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise BrokerError("request_replayed", "Reconciliation request was already used.", 409) from exc
                pending = connection.execute(
                    "SELECT 1 FROM broker_reconciliation_requests WHERE task_id = ? "
                    "AND evidence_json IS NULL AND request_id != ? LIMIT 1",
                    (task_id, request["request_id"]),
                ).fetchone()
                if pending is not None:
                    connection.execute(
                        "UPDATE broker_reconciliation_requests SET evidence_json = ? WHERE request_id = ?",
                        ('{"refused_before_cleanup":"worker_custody_unresolved"}', request["request_id"]),
                    )
                    view = self._reconciliation_view(connection, task_id)
                    view["binding"] = "custody_unresolved"
                    parsed.validate(max(now, int(time.time())))
                    connection.commit()
                    return view
                task = connection.execute(
                    "SELECT * FROM broker_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
                binding = "ok"
                if task is None:
                    binding = "task_unknown"
                elif any(task[column] != request[field] for column, field in (
                    ("allocation_id", "allocation_id"), ("snapshot_digest", "snapshot_digest"),
                    ("image_digest", "image_digest"), ("profile", "resource_profile"),
                )):
                    binding = "mismatch"
                else:
                    slot = connection.execute(
                        "SELECT state, task_id, allocation_id, owner_token_hash "
                        "FROM broker_slots WHERE slot_id = ?",
                        (task["slot_id"],),
                    ).fetchone() if task["slot_id"] else None
                    if (
                        not task["slot_id"] or slot is None
                        or slot["state"] not in {"free", "allocated", "quarantined"}
                        or slot["task_id"] not in {None, task_id}
                        or (slot["state"] == "free") != (slot["task_id"] is None)
                        or (
                            slot["state"] == "free" and (
                                task["state"] != "removed" or request["mode"] == "remove"
                                or slot["allocation_id"] is not None or slot["owner_token_hash"] is not None
                            )
                        )
                        or (
                            slot["task_id"] == task_id and (
                                slot["allocation_id"] != task["allocation_id"]
                                or not isinstance(slot["owner_token_hash"], str) or not slot["owner_token_hash"]
                                or not isinstance(task["slot_owner_token_hash"], str) or not task["slot_owner_token_hash"]
                                or not hmac.compare_digest(slot["owner_token_hash"], task["slot_owner_token_hash"])
                            )
                        )
                    ) or (
                        task["slot_id"] and self._slot_has_other_custody(connection, task["slot_id"], task_id)
                    ):
                        binding = "custody_unresolved"
                    container = connection.execute(
                        "SELECT allocation_id, image_digest, snapshot_digest, resource_profile "
                        "FROM broker_containers WHERE task_id = ?",
                        (task_id,),
                    ).fetchone()
                    if container is not None and (
                        container["allocation_id"] != task["allocation_id"]
                        or container["image_digest"] != task["image_digest"]
                        or container["snapshot_digest"] != task["snapshot_digest"]
                        or container["resource_profile"] != task["profile"]
                    ):
                        binding = "mismatch"
                if binding == "ok" and connection.execute(
                    "SELECT 1 FROM broker_operations WHERE task_id = ? AND state IN ('claimed', 'running') LIMIT 1",
                    (task_id,),
                ).fetchone() is not None:
                    binding = "operation_active"
                if binding == "ok" and request["lease_generation"] <= task["lease_generation"]:
                    binding = "stale_generation"
                if binding != "ok" and (
                    request["mode"] == "remove"
                    or binding in {"operation_active", "stale_generation", "custody_unresolved"}
                ):
                    connection.execute(
                        "UPDATE broker_reconciliation_requests SET evidence_json = ? WHERE request_id = ?",
                        (f'{{"refused_before_cleanup":"{binding}"}}', request["request_id"]),
                    )
                if binding == "ok":
                    connection.execute(
                        "UPDATE broker_tasks SET lease_generation = ?, fencing_token_hash = ?, updated_at = ? "
                        "WHERE task_id = ?",
                        (
                            request["lease_generation"], reconciliation_fence(request["request_id"]),
                            now, task_id,
                        ),
                    )
                    if request["mode"] == "remove" and task["state"] != "removed":
                        connection.execute(
                            "UPDATE broker_tasks SET state = 'cleaning_up', updated_at = ? WHERE task_id = ?",
                            (now, task_id),
                        )
                        connection.execute(
                            "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                            "WHERE task_id = ? AND allocation_id = ? AND state != 'free'",
                            (now, task_id, task["allocation_id"]),
                        )
                view = self._reconciliation_view(connection, task_id)
                parsed.validate(max(now, int(time.time())))
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        view["binding"] = binding
        return view

    def finish_reconciliation(self, request: ReconciliationRequest, evidence: str) -> None:
        """Atomically record proven absence and return the exact quarantined slot to the pool."""
        self._require_ownership_authority()
        if not isinstance(request, ReconciliationRequest) or request.mode != "remove":
            raise BrokerError("reconciliation_fenced", "Reconciliation authority was superseded.", 409)
        if not evidence or len(evidence) > 4096:
            raise BrokerError("slot_release_evidence_invalid", "Reconciliation evidence is invalid.", 500)
        task_id, allocation_id, request_id = request.task_id, request.allocation_id, request.request_id
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = int(time.time())
                request.validate(now)
                recorded = connection.execute(
                    "SELECT task_id, allocation_id, mode, lease_generation, request_digest, evidence_json "
                    "FROM broker_reconciliation_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if (
                    recorded is None
                    or (recorded["task_id"], recorded["allocation_id"], recorded["mode"],
                        recorded["lease_generation"]) != (
                            task_id, allocation_id, request.mode, request.lease_generation,
                        )
                    or not isinstance(recorded["request_digest"], str)
                    or not hmac.compare_digest(recorded["request_digest"], request.digest())
                    or recorded["evidence_json"] is not None
                ):
                    raise BrokerError("reconciliation_fenced", "Reconciliation authority was superseded.", 409)
                task = connection.execute(
                    "SELECT * FROM broker_tasks WHERE task_id = ?", (task_id,),
                ).fetchone()
                if (
                    task is None or task["allocation_id"] != allocation_id
                    or task["state"] not in {"cleaning_up", "removed"}
                    or not hmac.compare_digest(task["fencing_token_hash"], reconciliation_fence(request_id))
                ):
                    raise BrokerError("reconciliation_fenced", "Reconciliation authority was superseded.", 409)
                if connection.execute(
                    "SELECT 1 FROM broker_operations WHERE task_id = ? AND state IN ('claimed', 'running') LIMIT 1",
                    (task_id,),
                ).fetchone() is not None:
                    raise BrokerError("operation_active", "A Broker operation is still active.", 409)
                if connection.execute(
                    "SELECT 1 FROM broker_operations WHERE task_id = ? AND state = 'uncertain' LIMIT 1",
                    (task_id,),
                ).fetchone() is not None:
                    raise BrokerError(
                        "worker_custody_unresolved", "Uncertain operation custody is not proven.", 409,
                    )
                if task["slot_id"] and self._slot_has_other_custody(connection, task["slot_id"], task_id):
                    raise BrokerError("worker_custody_unresolved", "Quota-slot custody is unresolved.", 409)
                container = connection.execute(
                    "SELECT container_id FROM broker_containers WHERE task_id = ?", (task_id,),
                ).fetchone()
                if container is not None and not container["container_id"]:
                    raise BrokerError(
                        "container_identity_unrecorded",
                        "A reserved allocation without a recorded container identity cannot be proven absent.",
                        409,
                    )
                if container is None and connection.execute(
                    "SELECT 1 FROM broker_operations WHERE task_id = ? AND kind = 'start' LIMIT 1",
                    (task_id,),
                ).fetchone() is not None:
                    raise BrokerError(
                        "container_reservation_missing",
                        "A start operation exists without a write-ahead container reservation.",
                        409,
                    )
                connection.execute(
                    "UPDATE broker_containers SET lifecycle_state = 'removed', "
                    "cleanup_evidence = coalesce(cleanup_evidence, ?), reconciliation_evidence = ? "
                    "WHERE task_id = ? AND allocation_id = ?",
                    (evidence, f"verified_absent:{evidence}", task_id, allocation_id),
                )
                connection.execute(
                    "UPDATE broker_tasks SET state = 'removed', updated_at = ? WHERE task_id = ?",
                    (now, task_id),
                )
                if task["slot_id"]:
                    released = connection.execute(
                        "UPDATE broker_slots SET state = 'free', task_id = NULL, allocation_id = NULL, "
                        "owner_token_hash = NULL, release_evidence = ?, updated_at = ? "
                        "WHERE slot_id = ? AND task_id = ? AND allocation_id = ? "
                        "AND owner_token_hash = ? AND state IN ('allocated', 'quarantined')",
                        (evidence, now, task["slot_id"], task_id, allocation_id, task["slot_owner_token_hash"]),
                    )
                    if released.rowcount != 1:
                        raise BrokerError(
                            "worker_custody_unresolved", "Exact quota-slot release was not established.", 409,
                        )
                else:
                    raise BrokerError("worker_custody_unresolved", "Task quota-slot identity is missing.", 409)
                request.validate(max(now, int(time.time())))
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def abandon_reconciliation(self, task_id: str, allocation_id: str) -> None:
        """Keep an unproven allocation fenced: task uncertain, container and slot quarantined."""
        now = int(time.time())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._fence_pending_slot_release(connection, task_id, now)
                connection.execute(
                    "UPDATE broker_tasks SET state = 'uncertain', updated_at = ? "
                    "WHERE task_id = ? AND allocation_id = ? AND state = 'cleaning_up'",
                    (now, task_id, allocation_id),
                )
                connection.execute(
                    "UPDATE broker_containers SET lifecycle_state = 'quarantined' "
                    "WHERE task_id = ? AND allocation_id = ? AND lifecycle_state != 'removed'",
                    (task_id, allocation_id),
                )
                connection.execute(
                    "UPDATE broker_slots SET state = 'quarantined', updated_at = ? "
                    "WHERE task_id = ? AND allocation_id = ? AND state != 'free'",
                    (now, task_id, allocation_id),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def store_reconciliation_evidence(self, request_id: str, evidence_json: str) -> None:
        if not evidence_json or len(evidence_json) > 256 * 1024:
            raise BrokerError("reconciliation_evidence_invalid", "Reconciliation evidence is invalid.", 500)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE broker_reconciliation_requests SET evidence_json = ? "
                "WHERE request_id = ? AND evidence_json IS NULL",
                (evidence_json, request_id),
            )
            if cursor.rowcount != 1:
                raise BrokerError("reconciliation_evidence_conflict", "Reconciliation evidence already exists.", 409)

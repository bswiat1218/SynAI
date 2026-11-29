from __future__ import annotations

import contextlib
import os
import sqlite3
import stat
from collections.abc import Iterator
from pathlib import Path

from synai.storage import ConversationStorage, checked_path


PRODUCTION_TASK_STATES = (
    "created", "snapshot_bound", "context_ready", "planned", "awaiting_approval",
    "approved", "admitted", "executing", "verifying", "repairing", "reviewing",
    "collecting", "cleanup", "completed", "denied", "failed", "cancelled",
    "timed_out", "interrupted", "uncertain",
)
_STATE_CHECK = ", ".join(f"'{state}'" for state in PRODUCTION_TASK_STATES)
_PRODUCTION_TASK_SCHEMA = (
    f"""
    CREATE TABLE production_tasks (
        task_id TEXT PRIMARY KEY CHECK(length(task_id) = 32)
            REFERENCES distributed_tasks(task_id),
        project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
        device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
        binding_id TEXT NOT NULL REFERENCES workspace_bindings(binding_id),
        snapshot_id TEXT NOT NULL REFERENCES immutable_snapshots(snapshot_id),
        manifest_digest TEXT NOT NULL CHECK(length(manifest_digest) = 64),
        principal_digest TEXT NOT NULL CHECK(length(principal_digest) = 64),
        goal TEXT NOT NULL,
        goal_digest TEXT NOT NULL CHECK(length(goal_digest) = 64),
        autonomy_mode TEXT NOT NULL CHECK(autonomy_mode = 'supervised'),
        policy_version INTEGER NOT NULL CHECK(policy_version > 0),
        policy_fingerprint TEXT NOT NULL CHECK(length(policy_fingerprint) = 64),
        target_id TEXT NOT NULL CHECK(length(target_id) = 32),
        image_digest TEXT NOT NULL CHECK(length(image_digest) = 64),
        resource_profile TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ({_STATE_CHECK})),
        state_version INTEGER NOT NULL CHECK(state_version > 0),
        context_digest TEXT,
        plan_json TEXT,
        plan_id TEXT,
        plan_digest TEXT,
        route_json TEXT,
        route_digest TEXT,
        selected_model TEXT,
        checkpoint_json TEXT,
        result_json TEXT,
        result_digest TEXT,
        failure_code TEXT,
        failure_message TEXT,
        owner_id TEXT,
        owner_generation INTEGER NOT NULL DEFAULT 0 CHECK(owner_generation >= 0),
        owner_expires_at INTEGER,
        creation_key TEXT NOT NULL UNIQUE,
        request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
        revoked_at INTEGER,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )
    """,
    "CREATE INDEX production_tasks_project ON production_tasks(project_id, created_at DESC)",
    """
    CREATE TABLE production_task_approvals (
        approval_id TEXT PRIMARY KEY CHECK(length(approval_id) = 32),
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        plan_id TEXT NOT NULL,
        plan_digest TEXT NOT NULL CHECK(length(plan_digest) = 64),
        scope_json TEXT NOT NULL,
        scope_digest TEXT NOT NULL CHECK(length(scope_digest) = 64),
        authority_json TEXT NOT NULL,
        authority_digest TEXT NOT NULL CHECK(length(authority_digest) = 64),
        decision TEXT NOT NULL CHECK(decision IN
            ('pending', 'approved', 'denied', 'expired', 'superseded', 'revoked')),
        requested_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        decided_at INTEGER,
        decided_by TEXT,
        decision_key TEXT UNIQUE
    )
    """,
    "CREATE INDEX production_task_approvals_task ON production_task_approvals(task_id, decision)",
    """
    CREATE TABLE production_task_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        state_version INTEGER NOT NULL,
        from_state TEXT NOT NULL,
        to_state TEXT NOT NULL,
        owner_generation INTEGER NOT NULL,
        event_key TEXT NOT NULL UNIQUE,
        detail_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        UNIQUE(task_id, state_version)
    )
    """,
    """
    CREATE TABLE production_task_operations (
        operation_id TEXT PRIMARY KEY CHECK(length(operation_id) = 32),
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        sequence INTEGER NOT NULL CHECK(sequence > 0),
        kind TEXT NOT NULL,
        arguments_digest TEXT NOT NULL CHECK(length(arguments_digest) = 64),
        step_id TEXT,
        owner_generation INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN
            ('intent', 'claimed', 'dispatched', 'completed', 'failed', 'uncertain', 'refused')),
        claim_id TEXT,
        result_digest TEXT,
        error_code TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(task_id, sequence)
    )
    """,
    """
    CREATE TABLE production_execution_slot (
        slot INTEGER PRIMARY KEY CHECK(slot = 1),
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        acquired_at INTEGER NOT NULL
    )
    """,
)

_RECONCILIATION_SCHEMA = (
    # Write-ahead record of every signed Broker reconciliation request; one generation per task.
    """
    CREATE TABLE production_reconciliation_requests (
        request_id TEXT PRIMARY KEY CHECK(length(request_id) = 32),
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        allocation_id TEXT NOT NULL CHECK(length(allocation_id) = 32),
        mode TEXT NOT NULL CHECK(mode IN ('inspect', 'remove')),
        lease_generation INTEGER NOT NULL CHECK(lease_generation > 1),
        request_json TEXT NOT NULL,
        request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
        requested_by TEXT NOT NULL CHECK(length(requested_by) = 64),
        state TEXT NOT NULL CHECK(state IN ('sent', 'answered', 'failed')),
        error_code TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(task_id, lease_generation)
    )
    """,
    """
    CREATE TABLE production_reconciliation_evidence (
        evidence_id TEXT PRIMARY KEY CHECK(length(evidence_id) = 32),
        request_id TEXT NOT NULL UNIQUE REFERENCES production_reconciliation_requests(request_id),
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        evidence_json TEXT NOT NULL,
        evidence_digest TEXT NOT NULL CHECK(length(evidence_digest) = 64),
        peer_identity TEXT NOT NULL CHECK(length(peer_identity) = 64),
        observed_state TEXT NOT NULL,
        releasable INTEGER NOT NULL CHECK(releasable IN (0, 1)),
        refusal_code TEXT,
        received_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE production_reconciliation_decisions (
        idempotency_key TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        evidence_id TEXT NOT NULL REFERENCES production_reconciliation_evidence(evidence_id),
        decision TEXT NOT NULL CHECK(decision IN ('release', 'retain')),
        decided_by TEXT NOT NULL CHECK(length(decided_by) = 64),
        request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),
        outcome_json TEXT NOT NULL,
        decided_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE production_reconciliation_audit (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES production_tasks(task_id),
        actor TEXT NOT NULL CHECK(length(actor) = 64),
        action TEXT NOT NULL,
        detail_json TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )
    """,
    "CREATE INDEX production_reconciliation_audit_task ON production_reconciliation_audit(task_id, audit_id)",
    # Durable record that the Broker acknowledged (began) a claim; survives later revocation.
    """
    CREATE TABLE broker_claim_acknowledgements (
        claim_id TEXT PRIMARY KEY CHECK(length(claim_id) = 32) REFERENCES broker_claims(claim_id),
        acknowledged_at INTEGER NOT NULL
    )
    """,
    # Conservative backfill: before v13 a revoked claim lost its running state, so any claim
    # whose operation may have reached the Broker counts as acknowledged.
    """
    INSERT OR IGNORE INTO broker_claim_acknowledgements(claim_id, acknowledged_at)
    SELECT c.claim_id, c.issued_at FROM broker_claims c
    LEFT JOIN production_task_operations o ON o.claim_id = c.claim_id
    WHERE c.state IN ('running', 'completed', 'uncertain')
       OR o.state IN ('dispatched', 'completed', 'uncertain')
    """,
)


class MetadataDatabase:
    """Private, versioned browser-service metadata, separate from conversation history."""

    SCHEMA_VERSION = 18

    def __init__(self, data_root: Path) -> None:
        self.storage = ConversationStorage(data_root)
        self.directory = checked_path(self.storage.root / "web")
        self.path = checked_path(self.directory / "metadata.sqlite3")

    def initialize(self) -> None:
        self.storage.initialize()
        self._private_directory(self.directory)
        if self.path.exists() or self.path.is_symlink():
            checked_path(self.path)
            info = self.path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Web metadata must be a private regular file owned by this user")
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, self.SCHEMA_VERSION}:
                raise ValueError("Unsupported web metadata schema version")
            if version == 0:
                connection.executescript(
                    """
                    BEGIN EXCLUSIVE;
                    CREATE TABLE credentials (
                        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                        password_hash TEXT NOT NULL
                    );
                    CREATE TABLE sessions (
                        token_hash TEXT PRIMARY KEY,
                        csrf_hash TEXT NOT NULL,
                        created_at INTEGER NOT NULL,
                        expires_at INTEGER NOT NULL
                    );
                    CREATE INDEX sessions_expiry ON sessions(expires_at);
                    CREATE TABLE login_limits (
                        peer_hash TEXT PRIMARY KEY,
                        window_start INTEGER NOT NULL,
                        attempts INTEGER NOT NULL,
                        blocked_until INTEGER NOT NULL
                    );
                    CREATE INDEX login_limits_age ON login_limits(window_start);
                    CREATE TABLE projects (
                        project_id TEXT PRIMARY KEY,
                        workspace_key TEXT NOT NULL UNIQUE,
                        display_name TEXT NOT NULL,
                        device_id INTEGER NOT NULL,
                        inode INTEGER NOT NULL,
                        owner_uid INTEGER NOT NULL,
                        registered_at INTEGER NOT NULL
                    );
                    CREATE TABLE workspace_lease_generations (
                        workspace_key TEXT NOT NULL,
                        generation INTEGER NOT NULL,
                        owner_id TEXT NOT NULL,
                        workflow_id TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        label TEXT NOT NULL,
                        token_hash TEXT NOT NULL,
                        acquired_at INTEGER NOT NULL,
                        released_at INTEGER,
                        status TEXT NOT NULL,
                        PRIMARY KEY (workspace_key, generation)
                    );
                    CREATE INDEX lease_latest ON workspace_lease_generations(
                        workspace_key, generation DESC
                    );
                    PRAGMA user_version = 2;
                    COMMIT;
                    """
                )
            elif version == 1:
                connection.execute("BEGIN EXCLUSIVE")
                try:
                    columns = {
                        row["name"]
                        for row in connection.execute(
                            "PRAGMA table_info(workspace_lease_generations)",
                        ).fetchall()
                    }
                    if "label" not in columns:
                        connection.execute(
                            "ALTER TABLE workspace_lease_generations "
                            "ADD COLUMN label TEXT NOT NULL DEFAULT ''",
                        )
                    connection.execute("PRAGMA user_version = 2")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            elif version == 2:
                self._migrate_to_distributed_v3(connection)
            current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 2:
                self._migrate_to_distributed_v3(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 3:
                self._migrate_to_web_chat_v4(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 4:
                self._migrate_to_project_activity_v5(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 5:
                self._migrate_to_broker_authority_v6(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 6:
                self._migrate_to_snapshot_staging_v7(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 7:
                self._migrate_to_snapshot_entries_v8(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 8:
                self._migrate_to_snapshot_storage_entries_v9(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 9:
                self._migrate_to_snapshot_commit_journal_v10(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 10:
                self._migrate_to_snapshot_recovery_v11(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 11:
                self._migrate_to_production_tasks_v12(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 12:
                self._migrate_to_reconciliation_v13(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 13:
                self._migrate_to_task_image_profile_v14(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 14:
                self._migrate_to_reconciliation_indexes_v15(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 15:
                self._migrate_to_creation_recovery_v16(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 16:
                self._migrate_to_creation_recovery_v17(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version == 17:
                self._migrate_to_reconciliation_pending_index_v18(connection)
                current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version != self.SCHEMA_VERSION:
                raise ValueError("Web metadata migration did not reach the current schema version")
        os.chmod(self.path, 0o600)

    @staticmethod
    def _migrate_to_distributed_v3(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE logical_projects (
                    project_id TEXT PRIMARY KEY CHECK(length(project_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    registration_key_hash TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active', 'archived'))
                );
                CREATE TABLE pairing_challenges (
                    challenge_id TEXT PRIMARY KEY CHECK(length(challenge_id) = 32),
                    secret_hash TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    consumed_at INTEGER,
                    device_id TEXT
                );
                CREATE INDEX pairing_challenge_expiry ON pairing_challenges(expires_at);
                CREATE TABLE paired_devices (
                    device_id TEXT PRIMARY KEY CHECK(length(device_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    public_key BLOB NOT NULL,
                    key_fingerprint TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL CHECK(state IN ('pending', 'authorized', 'revoked')),
                    protocol_version INTEGER NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    credential_hash TEXT NOT NULL UNIQUE,
                    credential_expires_at INTEGER NOT NULL,
                    credential_generation INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    authorized_at INTEGER,
                    revoked_at INTEGER,
                    last_seen_at INTEGER
                );
                CREATE INDEX paired_devices_state ON paired_devices(state, created_at);
                CREATE TABLE workspace_bindings (
                    binding_id TEXT PRIMARY KEY CHECK(length(binding_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
                    device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
                    display_name TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('active', 'stale', 'revoked')),
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER,
                    revoked_at INTEGER,
                    UNIQUE(project_id, device_id, display_name)
                );
                CREATE INDEX workspace_bindings_owner
                    ON workspace_bindings(project_id, device_id, state);
                CREATE TABLE snapshot_uploads (
                    upload_id TEXT PRIMARY KEY CHECK(length(upload_id) = 32),
                    project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
                    device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
                    binding_id TEXT NOT NULL REFERENCES workspace_bindings(binding_id),
                    idempotency_key_hash TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('receiving', 'committing', 'committed', 'expired', 'failed')),
                    manifest_json TEXT NOT NULL,
                    reserved_bytes INTEGER NOT NULL CHECK(reserved_bytes >= 0),
                    created_at INTEGER NOT NULL,
                    deadline INTEGER NOT NULL,
                    snapshot_id TEXT,
                    UNIQUE(device_id, idempotency_key_hash)
                );
                CREATE INDEX snapshot_uploads_active ON snapshot_uploads(state, deadline);
                CREATE TABLE snapshot_upload_chunks (
                    upload_id TEXT NOT NULL REFERENCES snapshot_uploads(upload_id) ON DELETE CASCADE,
                    file_index INTEGER NOT NULL CHECK(file_index >= 0),
                    chunk_index INTEGER NOT NULL CHECK(chunk_index >= 0),
                    byte_length INTEGER NOT NULL CHECK(byte_length >= 0),
                    sha256 TEXT NOT NULL,
                    PRIMARY KEY(upload_id, file_index, chunk_index)
                );
                CREATE TABLE immutable_snapshots (
                    snapshot_id TEXT PRIMARY KEY CHECK(length(snapshot_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
                    device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
                    binding_id TEXT NOT NULL REFERENCES workspace_bindings(binding_id),
                    manifest_json TEXT NOT NULL,
                    manifest_digest TEXT NOT NULL,
                    total_bytes INTEGER NOT NULL CHECK(total_bytes >= 0),
                    state TEXT NOT NULL CHECK(state IN ('available', 'expired')),
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER
                );
                CREATE INDEX immutable_snapshots_project
                    ON immutable_snapshots(project_id, created_at DESC);
                CREATE TABLE device_request_nonces (
                    device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
                    nonce TEXT NOT NULL,
                    expires_at INTEGER NOT NULL,
                    PRIMARY KEY(device_id, nonce)
                );
                CREATE INDEX device_request_nonce_expiry ON device_request_nonces(expires_at);
                CREATE TABLE distributed_tasks (
                    task_id TEXT PRIMARY KEY CHECK(length(task_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
                    snapshot_id TEXT NOT NULL REFERENCES immutable_snapshots(snapshot_id),
                    device_id TEXT NOT NULL REFERENCES paired_devices(device_id),
                    binding_id TEXT NOT NULL REFERENCES workspace_bindings(binding_id),
                    state TEXT NOT NULL CHECK(state IN
                        ('not_enabled', 'queued', 'claimed', 'completed', 'failed', 'cancelled')),
                    execution_target TEXT NOT NULL,
                    required_capabilities_json TEXT NOT NULL,
                    execution_claim TEXT,
                    fencing_generation INTEGER NOT NULL DEFAULT 0,
                    approval_reference TEXT,
                    result_reference TEXT,
                    error_reference TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE memory_associations (
                    association_id TEXT PRIMARY KEY CHECK(length(association_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    legacy_identity TEXT NOT NULL,
                    project_id TEXT NOT NULL REFERENCES logical_projects(project_id),
                    status TEXT NOT NULL CHECK(status = 'preview_only'),
                    provenance_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE(legacy_identity, project_id)
                );
                PRAGMA user_version = 3;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_web_chat_v4(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE web_conversations (
                    conversation_id TEXT PRIMARY KEY
                        CHECK(length(conversation_id) = 32),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    project_id TEXT REFERENCES logical_projects(project_id),
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    event_sequence INTEGER NOT NULL DEFAULT 0
                        CHECK(event_sequence >= 0)
                );
                CREATE INDEX web_conversations_recent
                    ON web_conversations(updated_at DESC, conversation_id);
                CREATE INDEX web_conversations_project
                    ON web_conversations(project_id, updated_at DESC);
                CREATE TABLE web_chat_events (
                    conversation_id TEXT NOT NULL
                        REFERENCES web_conversations(conversation_id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    created_at INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    PRIMARY KEY(conversation_id, sequence)
                );
                PRAGMA user_version = 4;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_project_activity_v5(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE project_activity_cursors (
                    project_id TEXT PRIMARY KEY
                        REFERENCES logical_projects(project_id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL CHECK(sequence >= 0)
                );
                CREATE TABLE project_activity_events (
                    project_id TEXT NOT NULL
                        REFERENCES logical_projects(project_id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    created_at INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    PRIMARY KEY(project_id, sequence)
                );
                PRAGMA user_version = 5;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_broker_authority_v6(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE broker_task_authorizations (
                    task_id TEXT PRIMARY KEY
                        REFERENCES distributed_tasks(task_id) ON DELETE CASCADE,
                    project_id TEXT NOT NULL
                        REFERENCES logical_projects(project_id),
                    snapshot_id TEXT NOT NULL
                        REFERENCES immutable_snapshots(snapshot_id),
                    snapshot_digest TEXT NOT NULL,
                    allocation_id TEXT NOT NULL UNIQUE,
                    target_id TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    plan_digest TEXT NOT NULL,
                    policy_id TEXT NOT NULL,
                    policy_version INTEGER NOT NULL CHECK(policy_version > 0),
                    decision_digest TEXT NOT NULL,
                    approval_id TEXT NOT NULL,
                    approval_digest TEXT NOT NULL,
                    image_digest TEXT NOT NULL,
                    image_profile_id TEXT NOT NULL,
                    resource_profile_id TEXT NOT NULL,
                    allowed_operations_json TEXT NOT NULL,
                    authorization_kind TEXT NOT NULL,
                    authorized_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );
                CREATE TABLE broker_task_leases (
                    task_id TEXT PRIMARY KEY
                        REFERENCES broker_task_authorizations(task_id) ON DELETE CASCADE,
                    generation INTEGER NOT NULL CHECK(generation > 0),
                    fencing_token TEXT NOT NULL,
                    fencing_token_hash TEXT NOT NULL,
                    allocation_id TEXT NOT NULL,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );
                CREATE TABLE broker_claims (
                    claim_id TEXT PRIMARY KEY CHECK(length(claim_id) = 32),
                    operation_id TEXT NOT NULL UNIQUE CHECK(length(operation_id) = 32),
                    task_id TEXT NOT NULL REFERENCES broker_task_authorizations(task_id),
                    project_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    allocation_id TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    claim_digest TEXT NOT NULL,
                    claim_json TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('issued', 'running', 'completed', 'failed', 'uncertain', 'revoked')),
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );
                CREATE INDEX broker_claims_task_state
                    ON broker_claims(task_id, state, expires_at);
                CREATE TABLE broker_snapshot_grants (
                    grant_id TEXT PRIMARY KEY CHECK(length(grant_id) = 32),
                    claim_id TEXT NOT NULL UNIQUE REFERENCES broker_claims(claim_id),
                    task_id TEXT NOT NULL REFERENCES broker_task_authorizations(task_id),
                    project_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    snapshot_digest TEXT NOT NULL,
                    allocation_id TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    replay_nonce TEXT NOT NULL UNIQUE,
                    max_files INTEGER NOT NULL,
                    max_bytes INTEGER NOT NULL,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    consumed_at INTEGER,
                    revoked_at INTEGER
                );
                CREATE TABLE broker_operation_provenance (
                    operation_id TEXT PRIMARY KEY REFERENCES broker_claims(operation_id),
                    claim_id TEXT NOT NULL UNIQUE REFERENCES broker_claims(claim_id),
                    task_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    claim_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('issued', 'running', 'completed', 'failed', 'uncertain', 'revoked')),
                    outcome_json TEXT,
                    outcome_digest TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE broker_task_results (
                    operation_id TEXT PRIMARY KEY REFERENCES broker_claims(operation_id),
                    claim_id TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    snapshot_digest TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    result_digest TEXT NOT NULL,
                    validated_at INTEGER NOT NULL
                );
                PRAGMA user_version = 6;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_snapshot_staging_v7(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE snapshot_view_staging (
                    snapshot_id TEXT PRIMARY KEY
                        REFERENCES immutable_snapshots(snapshot_id) ON DELETE CASCADE,
                    token TEXT NOT NULL UNIQUE CHECK(length(token) = 32 AND
                        token NOT GLOB '*[^0-9a-f]*'),
                    manifest_digest TEXT NOT NULL,
                    staging_device TEXT,
                    staging_inode TEXT,
                    CHECK ((staging_device IS NULL AND staging_inode IS NULL) OR
                        (staging_device IS NOT NULL AND staging_inode IS NOT NULL))
                );
                CREATE TABLE snapshot_views (
                    snapshot_id TEXT PRIMARY KEY
                        REFERENCES immutable_snapshots(snapshot_id) ON DELETE CASCADE,
                    manifest_digest TEXT NOT NULL,
                    device TEXT NOT NULL,
                    inode TEXT NOT NULL
                );
                PRAGMA user_version = 7;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_snapshot_entries_v8(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE snapshot_view_entries (
                    snapshot_id TEXT NOT NULL
                        REFERENCES immutable_snapshots(snapshot_id) ON DELETE CASCADE,
                    path TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('directory', 'file')),
                    device TEXT NOT NULL,
                    inode TEXT NOT NULL,
                    PRIMARY KEY(snapshot_id, path)
                );
                PRAGMA user_version = 8;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_snapshot_storage_entries_v9(connection: sqlite3.Connection) -> None:
        try:
            connection.executescript(
                """
                BEGIN EXCLUSIVE;
                CREATE TABLE snapshot_storage_entries (
                    owner_type TEXT NOT NULL CHECK(owner_type IN ('upload', 'snapshot')),
                    owner_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('directory', 'file')),
                    device TEXT NOT NULL,
                    inode TEXT NOT NULL,
                    PRIMARY KEY(owner_type, owner_id, path)
                );
                PRAGMA user_version = 9;
                COMMIT;
                """
            )
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_snapshot_commit_journal_v10(connection: sqlite3.Connection) -> None:
        # Charges stay NULL for legacy rows until SnapshotStore backfills them; admission
        # refuses NULL counters, so an unrecognized legacy row cannot be under-charged.
        statements = [
            f"ALTER TABLE {table} ADD COLUMN {column} INTEGER "
            f"CHECK({column} IS NULL OR {column} >= 0)"
            for table in (
                "snapshot_uploads", "immutable_snapshots", "snapshot_view_staging", "snapshot_views",
            )
            for column in ("charged_bytes", "charged_inodes")
        ]
        statements += [statement.strip() for statement in """
                CREATE TABLE snapshot_commit_journal (
                    snapshot_id TEXT PRIMARY KEY CHECK(length(snapshot_id) = 32 AND
                        snapshot_id NOT GLOB '*[^0-9a-f]*'),
                    upload_id TEXT NOT NULL UNIQUE REFERENCES snapshot_uploads(upload_id),
                    phase TEXT NOT NULL CHECK(phase IN
                        ('reserved', 'staging', 'sealed', 'published')),
                    manifest_json TEXT NOT NULL,
                    manifest_digest TEXT NOT NULL,
                    content_bytes INTEGER NOT NULL CHECK(content_bytes >= 0),
                    charged_bytes INTEGER NOT NULL CHECK(charged_bytes >= 0),
                    charged_inodes INTEGER NOT NULL CHECK(charged_inodes >= 0),
                    staging_device TEXT,
                    staging_inode TEXT,
                    created_at INTEGER NOT NULL,
                    quarantined_at INTEGER,
                    CHECK ((staging_device IS NULL AND staging_inode IS NULL) OR
                        (staging_device IS NOT NULL AND staging_inode IS NOT NULL)),
                    CHECK ((phase = 'reserved') = (staging_device IS NULL))
                );
                CREATE TABLE snapshot_storage_entries_v10 (
                    owner_type TEXT NOT NULL CHECK(owner_type IN ('upload', 'snapshot', 'commit')),
                    owner_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('directory', 'file')),
                    device TEXT NOT NULL,
                    inode TEXT NOT NULL,
                    PRIMARY KEY(owner_type, owner_id, path)
                );
                INSERT INTO snapshot_storage_entries_v10(owner_type, owner_id, path, kind, device, inode)
                    SELECT owner_type, owner_id, path, kind, device, inode
                    FROM snapshot_storage_entries;
                DROP TABLE snapshot_storage_entries;
                ALTER TABLE snapshot_storage_entries_v10 RENAME TO snapshot_storage_entries;
                """.split(";") if statement.strip()]
        connection.execute("BEGIN EXCLUSIVE")
        try:
            # Another process may have completed this migration while we waited for the lock.
            if connection.execute("PRAGMA user_version").fetchone()[0] != 9:
                connection.commit()
                return
            for statement in statements:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 10")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_snapshot_recovery_v11(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 10:
                connection.commit()
                return
            connection.execute(
                "ALTER TABLE snapshot_commit_journal ADD COLUMN recovery_contents_json TEXT",
            )
            connection.execute("PRAGMA user_version = 11")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_production_tasks_v12(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 11:
                connection.commit()
                return
            for statement in _PRODUCTION_TASK_SCHEMA:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 12")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_reconciliation_v13(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 12:
                connection.commit()
                return
            for statement in _RECONCILIATION_SCHEMA:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 13")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_task_image_profile_v14(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 13:
                connection.commit()
                return
            connection.execute("ALTER TABLE production_tasks ADD COLUMN image_profile_id TEXT")
            connection.execute("PRAGMA user_version = 14")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_reconciliation_indexes_v15(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 14:
                connection.commit()
                return
            connection.execute(
                "CREATE INDEX IF NOT EXISTS production_reconciliation_decisions_task "
                "ON production_reconciliation_decisions(task_id, decided_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS production_reconciliation_evidence_task "
                "ON production_reconciliation_evidence(task_id)"
            )
            connection.execute("PRAGMA user_version = 15")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_creation_recovery_v16(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 15:
                connection.commit()
                return
            session_columns = {row["name"] for row in connection.execute("PRAGMA table_info(sessions)")}
            if "task_creation_generation" not in session_columns:
                connection.execute(
                    "ALTER TABLE sessions ADD COLUMN task_creation_generation INTEGER NOT NULL DEFAULT 0 "
                    "CHECK(task_creation_generation >= 0)"
                )
            if "task_creation_pending" not in session_columns:
                connection.execute(
                    "ALTER TABLE sessions ADD COLUMN task_creation_pending TEXT REFERENCES production_tasks(task_id)"
                )
            task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(production_tasks)")}
            if "creation_generation" not in task_columns:
                connection.execute(
                    "ALTER TABLE production_tasks ADD COLUMN creation_generation INTEGER "
                    "CHECK(creation_generation IS NULL OR creation_generation >= 0)"
                )
            if "creation_acknowledged_at" not in task_columns:
                connection.execute("ALTER TABLE production_tasks ADD COLUMN creation_acknowledged_at INTEGER")
            if "creation_legacy" not in task_columns:
                connection.execute(
                    "ALTER TABLE production_tasks ADD COLUMN creation_legacy INTEGER NOT NULL DEFAULT 0 "
                    "CHECK(creation_legacy IN (0, 1))"
                )
                connection.execute("UPDATE production_tasks SET creation_legacy = 1")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS production_tasks_creation_generation "
                "ON production_tasks(principal_digest, creation_generation) WHERE creation_generation IS NOT NULL"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS production_tasks_legacy_creation_pending "
                "ON production_tasks(principal_digest, created_at, task_id) "
                "WHERE creation_legacy = 1 AND creation_acknowledged_at IS NULL"
            )
            connection.execute("PRAGMA user_version = 16")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_creation_recovery_v17(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 16:
                connection.commit()
                return
            task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(production_tasks)")}
            if "creation_legacy" not in task_columns:
                connection.execute(
                    "ALTER TABLE production_tasks ADD COLUMN creation_legacy INTEGER NOT NULL DEFAULT 0 "
                    "CHECK(creation_legacy IN (0, 1))"
                )
            connection.execute(
                "UPDATE production_tasks SET creation_legacy = 1 "
                "WHERE creation_generation IS NULL AND creation_acknowledged_at IS NULL"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS production_tasks_legacy_creation_pending "
                "ON production_tasks(principal_digest, created_at, task_id) "
                "WHERE creation_legacy = 1 AND creation_acknowledged_at IS NULL"
            )
            connection.execute("PRAGMA user_version = 17")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @staticmethod
    def _migrate_to_reconciliation_pending_index_v18(connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN EXCLUSIVE")
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != 17:
                connection.commit()
                return
            connection.execute(
                "CREATE INDEX IF NOT EXISTS production_reconciliation_pending "
                "ON production_reconciliation_requests(task_id, state, lease_generation)"
            )
            connection.execute("PRAGMA user_version = 18")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @contextlib.contextmanager
    def connect(self, *, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
        checked_path(self.directory)
        checked_path(self.path)
        connection = sqlite3.connect(
            self.path, timeout=2.0, isolation_level=None, check_same_thread=check_same_thread,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 2000")
        # Snapshot ownership journals rely on each COMMIT being durable before filesystem work.
        connection.execute("PRAGMA synchronous = FULL")
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _private_directory(path: Path) -> None:
        checked_path(path)
        if path.exists():
            info = path.stat()
            if (
                not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("Web metadata directory must be private and owned by this user")
        else:
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                MetadataDatabase._private_directory(path)

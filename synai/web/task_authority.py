"""Durable Core-side production task authorization for supervised Agent Tasks.

Phase 13F-B binds a task to its authenticated principal, logical project, paired
device, workspace binding, exact immutable snapshot, validated plan, model route,
policy, Broker target and a persisted plan approval.  Every consequential action
recomputes that binding from durable state; nothing here enables execution on
the Core host, and the Broker execution transport remains separately gated.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from synai.broker.operations import validate_operation
from synai.broker.protocol import BrokerError, canonical_json
from synai.broker.snapshots import validate_relative_path
from synai.coding_agent.policies import POLICY_VERSION, AutonomyMode, AutonomyPolicy
from synai.web.database import PRODUCTION_TASK_STATES, MetadataDatabase
from synai.web.distributed import DistributedError


PRODUCTION_AUTHORIZATION_KIND = "production_plan_approval"
APPROVAL_TTL_SECONDS = 1800
MAX_APPROVAL_TTL_SECONDS = 3600
OWNER_TTL_SECONDS = 120
# Broker authority fixed at admission: the runner's execution budget plus a cleanup grace period.
CLEANUP_GRACE_SECONDS = 300
EXECUTION_TTL_SECONDS = 1800 + CLEANUP_GRACE_SECONDS
MAX_REPAIR_ATTEMPTS = 2
MAX_GOAL_CHARACTERS = 16_384
MAX_PLAN_BYTES = 256 * 1024
MAX_ROUTE_BYTES = 32 * 1024
MAX_CHECKPOINT_BYTES = 512 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_SCOPE_PATHS = 128
MAX_SCOPE_CHECKS = 16
MAX_OPERATIONS_PER_TASK = 512
MAX_CREATION_GENERATION = 2**53 - 1
MAX_COMMAND_SQLITE_BYTES = 4096

_ID = re.compile(r"[a-f0-9]{32}\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_PROFILE = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
_KEY = re.compile(r"[A-Za-z0-9_.:-]{8,128}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")

PRE_ADMISSION_STATES = frozenset({
    "created", "snapshot_bound", "context_ready", "planned", "awaiting_approval", "approved",
})
EXECUTION_STATES = frozenset({
    "admitted", "executing", "verifying", "repairing", "reviewing", "collecting", "cleanup",
})
TERMINAL_STATES = frozenset({
    "completed", "denied", "failed", "cancelled", "timed_out", "interrupted", "uncertain",
})
# Terminal states that prove no Broker ownership remains; ``uncertain`` holds the slot.
SLOT_RELEASING_STATES = TERMINAL_STATES - {"uncertain"}
CLEANUP_OUTCOMES = frozenset({"completed", "failed", "cancelled", "timed_out"})
assert PRE_ADMISSION_STATES | EXECUTION_STATES | TERMINAL_STATES == set(PRODUCTION_TASK_STATES)

LIFECYCLE_KINDS = frozenset({
    "prepare", "start", "status", "complete", "collect", "cancel", "terminate", "remove",
})
READ_KINDS = frozenset({"read_file", "list_files"})
MUTATION_KINDS = frozenset({"write_file", "patch_file", "delete_file"})
# ``command`` is intentionally absent: model-generated commands are never representable.
PRODUCTION_BROKER_KINDS = LIFECYCLE_KINDS | READ_KINDS | MUTATION_KINDS | {"verify"}
_CLEANUP_KINDS = frozenset({"cancel", "terminate", "remove", "status"})
_STATE_KINDS: dict[str, frozenset[str]] = {
    "admitted": frozenset({"prepare", "start", "status"}) | _CLEANUP_KINDS,
    "executing": frozenset({"prepare", "start"}) | READ_KINDS | MUTATION_KINDS | _CLEANUP_KINDS,
    "verifying": frozenset({"verify"}) | READ_KINDS | _CLEANUP_KINDS,
    "repairing": READ_KINDS | MUTATION_KINDS | _CLEANUP_KINDS,
    "reviewing": READ_KINDS | _CLEANUP_KINDS,
    "collecting": frozenset({"complete", "collect"}) | _CLEANUP_KINDS,
    "cleanup": _CLEANUP_KINDS,
}

_TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset({"snapshot_bound", "failed", "cancelled"}),
    "snapshot_bound": frozenset({"context_ready", "failed", "cancelled"}),
    "context_ready": frozenset({"planned", "failed", "cancelled"}),
    "planned": frozenset({"awaiting_approval", "planned", "failed", "cancelled"}),
    "awaiting_approval": frozenset({
        "approved", "denied", "planned", "failed", "cancelled", "timed_out",
    }),
    "approved": frozenset({"admitted", "planned", "failed", "cancelled", "timed_out"}),
    "admitted": frozenset({"executing", "cleanup", "uncertain", "interrupted"}),
    "executing": frozenset({"verifying", "cleanup", "uncertain"}),
    "verifying": frozenset({"repairing", "reviewing", "cleanup", "uncertain"}),
    "repairing": frozenset({"verifying", "cleanup", "uncertain"}),
    "reviewing": frozenset({"collecting", "cleanup", "uncertain"}),
    "collecting": frozenset({"cleanup", "uncertain"}),
    "cleanup": CLEANUP_OUTCOMES | {"uncertain"},
    # Only ``reconcile_uncertain`` leaves ``uncertain``; owned actions never accept that state.
    "uncertain": frozenset({"failed"}),
}


def digest_json(value: object) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def principal_digest(token_hash: str) -> str:
    """Bind tasks to the authenticated web session identity without storing it."""
    if not isinstance(token_hash, str) or not _HASH.fullmatch(token_hash):
        raise DistributedError("task_principal_invalid", "Authenticated principal is invalid.", 401)
    return hashlib.sha256(b"synai-web-principal:v1:" + token_hash.encode("ascii")).hexdigest()


def _pending_legacy_task(connection: sqlite3.Connection, principal: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT task_id FROM production_tasks WHERE principal_digest = ? AND creation_legacy = 1 "
        "AND creation_acknowledged_at IS NULL ORDER BY created_at, task_id LIMIT 1",
        (principal,),
    ).fetchone()


def route_digest(route: dict[str, Any]) -> str:
    """Digest only stable routing identity, not per-selection timestamps or IDs."""
    stable: dict[str, Any] = {}
    for role, decision in sorted(route.items()):
        if not isinstance(decision, dict):
            raise ValueError("Route decision is invalid")
        stable[role] = {
            key: decision.get(key) for key in (
                "role", "stage_id", "selected_model", "provider_identity",
                "endpoint_fingerprint", "configuration_fingerprint", "strategy",
                "required_capabilities", "validated_capabilities",
            )
        }
    return digest_json(stable)


@dataclass(frozen=True)
class ExecutionTarget:
    """Core-configured Broker target; never chosen by the model or browser."""

    target_id: str
    image_digest: str
    image_profile_id: str
    resource_profile_id: str

    def validate(self) -> None:
        if (
            not isinstance(self.target_id, str) or not _ID.fullmatch(self.target_id)
            or not isinstance(self.image_digest, str) or not _HASH.fullmatch(self.image_digest)
            or not isinstance(self.image_profile_id, str) or not _PROFILE.fullmatch(self.image_profile_id)
            or not isinstance(self.resource_profile_id, str)
            or not _PROFILE.fullmatch(self.resource_profile_id)
        ):
            raise DistributedError("execution_target_invalid", "Execution target is invalid.", 422)


@dataclass(frozen=True)
class TaskOwner:
    task_id: str
    owner_id: str
    generation: int


def build_scope(
    plan: dict[str, Any],
    manifest_paths: Iterable[str],
    checks: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Derive the exact Broker operation scope covered by a plan approval."""
    existing = frozenset(manifest_paths)
    paths: dict[str, set[str]] = {}
    for step in plan.get("steps", []):
        operations = set(step.get("operations", []))
        for path in step.get("paths", []):
            path = validate_relative_path(path)
            kinds = paths.setdefault(path, set())
            if "create" in operations and path not in existing:
                kinds.add("write_file")
            if "modify" in operations and path in existing:
                kinds.update({"write_file", "patch_file"})
            if "delete" in operations and path in existing:
                kinds.add("delete_file")
    paths = {path: kinds for path, kinds in paths.items() if kinds}
    if len(paths) > MAX_SCOPE_PATHS:
        raise DistributedError("approval_scope_invalid", "Approval scope exceeds its path bound.", 422)
    approved_checks = []
    seen_checks: set[str] = set()
    for check in checks:
        if set(check) != {"check_id", "argv", "cwd"}:
            raise DistributedError("approval_scope_invalid", "Verification check scope is invalid.", 422)
        try:
            validated = validate_operation("verify", {"argv": list(check["argv"]), "cwd": check["cwd"]})
        except BrokerError as exc:
            raise DistributedError("approval_scope_invalid", "Verification check is outside the Broker grammar.", 422) from exc
        check_id = check["check_id"]
        if not isinstance(check_id, str) or not re.fullmatch(r"check-[a-z0-9]+(?:-[a-z0-9]+)*", check_id) or check_id in seen_checks:
            raise DistributedError("approval_scope_invalid", "Verification check identity is invalid.", 422)
        seen_checks.add(check_id)
        approved_checks.append({"check_id": check_id, **validated})
    if len(approved_checks) > MAX_SCOPE_CHECKS:
        raise DistributedError("approval_scope_invalid", "Approval scope exceeds its check bound.", 422)
    kinds = set(LIFECYCLE_KINDS | READ_KINDS)
    for path_kinds in paths.values():
        kinds |= path_kinds
    if approved_checks:
        kinds.add("verify")
    return {
        "schema_version": 1,
        "kinds": sorted(kinds),
        "paths": {path: sorted(kinds) for path, kinds in sorted(paths.items())},
        "checks": approved_checks,
        "max_repairs": MAX_REPAIR_ATTEMPTS,
    }


def operation_in_scope(
    scope: dict[str, Any], state: str, kind: str, arguments: dict[str, Any],
) -> str | None:
    """Return a refusal code, or ``None`` when the operation is inside the approved scope."""
    if kind not in PRODUCTION_BROKER_KINDS or kind not in scope.get("kinds", ()):
        return "operation_not_approved"
    if kind not in _STATE_KINDS.get(state, frozenset()):
        return "operation_state_invalid"
    if kind in MUTATION_KINDS:
        allowed = scope.get("paths", {}).get(arguments.get("path"))
        if not allowed or kind not in allowed:
            return "operation_path_not_approved"
    if kind == "verify":
        if not any(
            check["argv"] == arguments.get("argv") and check["cwd"] == arguments.get("cwd")
            for check in scope.get("checks", ())
        ):
            return "verification_not_approved"
    return None


class ProductionTaskAuthority:
    """Persisted SUPERVISED task lifecycle and plan-approval authority."""

    def __init__(
        self,
        database: MetadataDatabase,
        *,
        policy: AutonomyPolicy,
        targets: dict[str, ExecutionTarget],
        approval_ttl_seconds: int = APPROVAL_TTL_SECONDS,
        owner_ttl_seconds: int = OWNER_TTL_SECONDS,
        execution_ttl_seconds: int = EXECUTION_TTL_SECONDS,
    ) -> None:
        if type(approval_ttl_seconds) is not int or not 60 <= approval_ttl_seconds <= MAX_APPROVAL_TTL_SECONDS:
            raise ValueError("Approval lifetime is outside its bound")
        if type(owner_ttl_seconds) is not int or not 5 <= owner_ttl_seconds <= 3600:
            raise ValueError("Task ownership lifetime is outside its bound")
        if (
            type(execution_ttl_seconds) is not int
            or not CLEANUP_GRACE_SECONDS + 60 <= execution_ttl_seconds <= 4 * 3600
        ):
            raise ValueError("Execution authority lifetime is outside its bound")
        for target in targets.values():
            target.validate()
        self.database = database
        self.policy = policy
        self.targets = dict(targets)
        self.approval_ttl_seconds = approval_ttl_seconds
        self.owner_ttl_seconds = owner_ttl_seconds
        self.execution_ttl_seconds = execution_ttl_seconds

    # -- creation -----------------------------------------------------------------

    def create_task(
        self,
        *,
        principal_token_hash: str,
        project_id: str,
        snapshot_id: str,
        goal: str,
        autonomy_mode: str,
        target_id: str,
        idempotency_key: str,
        creation_generation: int,
        now: int | None = None,
    ) -> str:
        principal = principal_digest(principal_token_hash)
        if not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
            raise DistributedError("task_request_invalid", "Idempotency key is invalid.", 422)
        if not isinstance(goal, str) or not goal.strip() or len(goal) > MAX_GOAL_CHARACTERS:
            raise DistributedError("task_request_invalid", "Task goal must be bounded non-empty text.", 422)
        if type(creation_generation) is not int or not 0 <= creation_generation <= MAX_CREATION_GENERATION:
            raise DistributedError("task_request_invalid", "Creation generation is invalid.", 422)
        try:
            mode = AutonomyMode(autonomy_mode)
        except ValueError as exc:
            raise DistributedError("autonomy_mode_unsupported", "Autonomy mode is invalid.", 422) from exc
        if mode != AutonomyMode.SUPERVISED:
            # AGENT/AUTONOMOUS are never equivalent to an explicit persisted plan approval.
            raise DistributedError(
                "autonomy_mode_unsupported",
                "Production tasks currently require SUPERVISED plan approval.", 422,
            )
        if not _ID.fullmatch(str(project_id)) or not _ID.fullmatch(str(snapshot_id)):
            raise DistributedError("task_request_invalid", "Project or snapshot identity is invalid.", 422)
        request_digest = digest_json({
            "principal": principal, "project_id": project_id, "snapshot_id": snapshot_id,
            "goal": goal, "mode": mode.value, "target_id": target_id,
        })
        with self._transaction() as connection:
            timestamp = _now(now)
            session = connection.execute(
                "SELECT task_creation_generation, task_creation_pending FROM sessions "
                "WHERE token_hash = ? AND expires_at > ?",
                (principal_token_hash, timestamp),
            ).fetchone()
            if session is None:
                raise DistributedError("unauthenticated", "Authentication required.", 401)
            previous = connection.execute(
                "SELECT task_id, request_digest, creation_generation, creation_legacy "
                "FROM production_tasks WHERE creation_key = ?",
                (idempotency_key,),
            ).fetchone()
            if previous is not None:
                if not hmac.compare_digest(previous["request_digest"], request_digest) or (
                    previous["creation_legacy"] != 1 and previous["creation_generation"] != creation_generation
                ):
                    raise DistributedError("idempotency_conflict", "Idempotency key was used for a different task.", 409)
                return previous["task_id"]
            if session["task_creation_generation"] != creation_generation:
                raise DistributedError("task_creation_stale", "Task creation generation changed. Refresh recovery.", 409)
            if session["task_creation_pending"] is not None or _pending_legacy_task(connection, principal) is not None:
                raise DistributedError("task_creation_pending", "A task creation is awaiting acknowledgment.", 409)
            if creation_generation >= MAX_CREATION_GENERATION:
                raise DistributedError("task_creation_capacity", "Task creation generation is exhausted.", 409)
            if mode not in self.policy.configuration.permitted_modes:
                raise DistributedError("autonomy_mode_unsupported", "Trusted policy does not permit this mode.", 403)
            target = self.targets.get(target_id)
            if target is None:
                raise DistributedError("execution_target_unknown", "Execution target is not configured.", 404)
            snapshot = connection.execute(
                "SELECT * FROM immutable_snapshots WHERE snapshot_id = ? AND project_id = ? "
                "AND state = 'available' AND expires_at > ?",
                (snapshot_id, project_id, timestamp),
            ).fetchone()
            if snapshot is None:
                raise DistributedError("snapshot_not_found", "Available project snapshot was not found.", 404)
            self._require_source(connection, snapshot["project_id"], snapshot["device_id"], snapshot["binding_id"], timestamp)
            if connection.execute(
                "SELECT count(*) AS count FROM distributed_tasks WHERE project_id = ?", (project_id,),
            ).fetchone()["count"] >= 256:
                raise DistributedError("task_capacity", "Distributed task contract capacity is full.", 429)
            task_id = secrets.token_hex(16)
            connection.execute(
                "INSERT INTO distributed_tasks(task_id, schema_version, project_id, snapshot_id, "
                "device_id, binding_id, state, execution_target, required_capabilities_json, "
                "execution_claim, fencing_generation, approval_reference, result_reference, "
                "error_reference, created_at, updated_at) VALUES "
                "(?, 1, ?, ?, ?, ?, 'not_enabled', '', '[]', NULL, 0, NULL, NULL, NULL, ?, ?)",
                (task_id, project_id, snapshot_id, snapshot["device_id"], snapshot["binding_id"], timestamp, timestamp),
            )
            connection.execute(
                "INSERT INTO production_tasks(task_id, project_id, device_id, binding_id, snapshot_id, "
                "manifest_digest, principal_digest, goal, goal_digest, autonomy_mode, policy_version, "
                "policy_fingerprint, target_id, image_digest, image_profile_id, resource_profile, state, state_version, "
                "creation_key, request_digest, creation_generation, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'supervised', ?, ?, ?, ?, ?, ?, 'created', 1, ?, ?, ?, ?, ?)",
                (
                    task_id, project_id, snapshot["device_id"], snapshot["binding_id"], snapshot_id,
                    snapshot["manifest_digest"], principal, goal,
                    hashlib.sha256(goal.encode("utf-8")).hexdigest(), POLICY_VERSION,
                    self.policy.fingerprint, target.target_id, target.image_digest,
                    target.image_profile_id, target.resource_profile_id, idempotency_key, request_digest,
                    creation_generation, timestamp, timestamp,
                ),
            )
            self._event(connection, task_id, 1, "created", "created", 0, {"request_digest": request_digest}, timestamp)
            cursor = connection.execute(
                "UPDATE sessions SET task_creation_pending = ? WHERE token_hash = ? "
                "AND task_creation_generation = ? AND task_creation_pending IS NULL",
                (task_id, principal_token_hash, creation_generation),
            )
            if cursor.rowcount != 1:
                raise DistributedError("task_creation_stale", "Task creation generation changed. Refresh recovery.", 409)
        return task_id

    # -- ownership ---------------------------------------------------------------

    def acquire_owner(self, task_id: str, owner_id: str, *, now: int | None = None) -> TaskOwner:
        if not isinstance(owner_id, str) or not _ID.fullmatch(owner_id):
            raise DistributedError("task_owner_invalid", "Task owner identity is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, task_id)
            if row["state"] in TERMINAL_STATES:
                raise DistributedError("task_terminal", "Task has reached a terminal state.", 409)
            if row["failure_code"] == "worker_cleanup_unresolved":
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            if row["owner_id"] is not None:
                raise DistributedError("task_owner_conflict", "Another Core worker owns this task.", 409)
            generation = row["owner_generation"] + 1
            connection.execute(
                "UPDATE production_tasks SET owner_id = ?, owner_generation = ?, owner_expires_at = ?, "
                "updated_at = ? WHERE task_id = ? AND owner_generation = ?",
                (owner_id, generation, timestamp + self.owner_ttl_seconds, timestamp, task_id, row["owner_generation"]),
            )
        return TaskOwner(task_id, owner_id, generation)

    def renew_owner(self, owner: TaskOwner, *, now: int | None = None) -> None:
        """Heartbeat: extend a live lease without changing its fencing generation."""
        with self._transaction() as connection:
            timestamp = _now(now)
            self._owned(connection, owner, timestamp, tuple(PRE_ADMISSION_STATES | EXECUTION_STATES))

    def release_owner(self, owner: TaskOwner, *, now: int | None = None) -> None:
        with self._transaction() as connection:
            timestamp = _now(now)
            connection.execute(
                "UPDATE production_tasks SET owner_id = NULL, owner_expires_at = NULL, updated_at = ? "
                "WHERE task_id = ? AND owner_id = ? AND owner_generation = ? AND owner_expires_at > ?",
                (timestamp, owner.task_id, owner.owner_id, owner.generation, timestamp),
            )

    # -- pre-admission lifecycle ------------------------------------------------------

    def bind_snapshot(self, owner: TaskOwner, verification: dict[str, Any], *, now: int | None = None) -> None:
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("created",))
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            self._transition(connection, row, owner, "snapshot_bound", {"verification": verification}, timestamp)

    def record_context(self, owner: TaskOwner, context_digest: str, *, now: int | None = None) -> None:
        if not isinstance(context_digest, str) or not _HASH.fullmatch(context_digest):
            raise DistributedError("task_context_invalid", "Context digest is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("snapshot_bound",))
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            self._transition(
                connection, row, owner, "context_ready", {"context_digest": context_digest}, timestamp,
                context_digest=context_digest,
            )

    def record_plan(
        self,
        owner: TaskOwner,
        plan: dict[str, Any],
        route: dict[str, Any],
        *,
        now: int | None = None,
    ) -> str:
        """Persist a validated plan and route; any earlier approval is superseded."""
        plan_bytes = canonical_json(plan)
        route_bytes = canonical_json(route)
        if len(plan_bytes) > MAX_PLAN_BYTES or len(route_bytes) > MAX_ROUTE_BYTES:
            raise DistributedError("task_plan_invalid", "Plan or route exceeds its persisted bound.", 413)
        plan_json = plan_bytes.decode("utf-8")
        route_json = route_bytes.decode("utf-8")
        plan_id = plan.get("plan_id")
        if not isinstance(plan_id, str) or not _ID.fullmatch(plan_id) or not plan.get("steps"):
            raise DistributedError("task_plan_invalid", "Plan identity is invalid.", 422)
        implementation = route.get("implementation")
        if not isinstance(implementation, dict) or not isinstance(implementation.get("selected_model"), str):
            raise DistributedError("task_route_invalid", "Implementation route is missing.", 422)
        try:
            routed = route_digest(route)
        except ValueError as exc:
            raise DistributedError("task_route_invalid", "Route is invalid.", 422) from exc
        plan_digest = hashlib.sha256(plan_json.encode("utf-8")).hexdigest()
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(
                connection, owner, timestamp, ("context_ready", "planned", "awaiting_approval", "approved"),
            )
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            superseded = connection.execute(
                "UPDATE production_task_approvals SET decision = 'superseded', decided_at = ? "
                "WHERE task_id = ? AND decision IN ('pending', 'approved')",
                (timestamp, row["task_id"]),
            ).rowcount
            self._transition(
                connection, row, owner, "planned",
                {"plan_digest": plan_digest, "route_digest": routed, "superseded_approvals": superseded},
                timestamp, plan_json=plan_json, plan_id=plan_id, plan_digest=plan_digest,
                route_json=route_json, route_digest=routed,
                selected_model=implementation["selected_model"],
            )
        return plan_digest

    def request_approval(self, owner: TaskOwner, scope: dict[str, Any], *, now: int | None = None) -> dict[str, Any]:
        scope_json = canonical_json(scope).decode("utf-8")
        scope_digest = hashlib.sha256(scope_json.encode("utf-8")).hexdigest()
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("planned",))
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            self._require_policy_and_target(row)
            self._require_plan_integrity(row)
            # The approved scope is always re-derived from the persisted plan and exact manifest.
            manifest = connection.execute(
                "SELECT manifest_json FROM immutable_snapshots WHERE snapshot_id = ?", (row["snapshot_id"],),
            ).fetchone()
            try:
                manifest_paths = [entry["path"] for entry in json.loads(manifest["manifest_json"])["files"]]
                expected = build_scope(json.loads(row["plan_json"]), manifest_paths, [
                    {key: check[key] for key in ("check_id", "argv", "cwd")} for check in scope.get("checks", ())
                ])
            except (KeyError, TypeError, ValueError) as exc:
                raise DistributedError("approval_scope_invalid", "Approval scope is invalid.", 422) from exc
            if canonical_json(expected) != canonical_json(scope):
                raise DistributedError("approval_scope_invalid", "Approval scope does not match the plan.", 422)
            authority = self._authority_document(row, scope_digest)
            approval_id = secrets.token_hex(16)
            expires_at = timestamp + self.approval_ttl_seconds
            connection.execute(
                "INSERT INTO production_task_approvals(approval_id, task_id, plan_id, plan_digest, "
                "scope_json, scope_digest, authority_json, authority_digest, decision, requested_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    approval_id, row["task_id"], row["plan_id"], row["plan_digest"], scope_json,
                    scope_digest, canonical_json(authority).decode("utf-8"), digest_json(authority),
                    timestamp, expires_at,
                ),
            )
            self._transition(connection, row, owner, "awaiting_approval", {"approval_id": approval_id}, timestamp)
        return {
            "approval_id": approval_id, "plan_digest": row["plan_digest"], "scope": scope,
            "scope_digest": scope_digest, "authority_digest": digest_json(authority),
            "expires_at": expires_at,
        }

    def check_preparation(self, owner: TaskOwner, *, now: int | None = None) -> None:
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(PRE_ADMISSION_STATES))
            if self._cancel_requested(connection, owner.task_id):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            self._require_policy_and_target(row)

    def check_execution(self, owner: TaskOwner, *, now: int | None = None) -> None:
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES - {"cleanup"}))
            if self._cancel_requested(connection, owner.task_id):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            self._live_authority(connection, row, timestamp, pre_admission=False)

    def decide_approval(
        self,
        task_id: str,
        approval_id: str,
        *,
        principal_token_hash: str,
        approve: bool,
        expected_plan_digest: str,
        decision_key: str,
        now: int | None = None,
    ) -> str:
        """Record an explicit operator decision for the exact presented plan."""
        principal = principal_digest(principal_token_hash)
        if type(approve) is not bool or not isinstance(decision_key, str) or not _KEY.fullmatch(decision_key):
            raise DistributedError("approval_request_invalid", "Approval decision request is invalid.", 422)
        decision = "approved" if approve else "denied"
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, task_id)
            if not hmac.compare_digest(row["principal_digest"], principal):
                raise DistributedError("approval_principal_mismatch", "Approval principal does not own this task.", 403)
            if row["failure_code"] == "worker_cleanup_unresolved":
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            prior = connection.execute(
                "SELECT approval_id, task_id, decision, plan_digest FROM production_task_approvals WHERE decision_key = ?",
                (decision_key,),
            ).fetchone()
            if prior is not None:
                if (prior["approval_id"], prior["task_id"], prior["decision"]) != (approval_id, task_id, decision):
                    raise DistributedError("idempotency_conflict", "Decision key was used for another decision.", 409)
                if not hmac.compare_digest(prior["plan_digest"], expected_plan_digest or ""):
                    raise DistributedError("approval_plan_mismatch", "The presented plan differs from the decided plan.", 409)
                return decision
            if self._cancel_requested(connection, task_id):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            approval = connection.execute(
                "SELECT * FROM production_task_approvals WHERE approval_id = ? AND task_id = ?",
                (approval_id, task_id),
            ).fetchone()
            if approval is None:
                raise DistributedError("approval_not_found", "Approval was not found for this task.", 404)
            if approval["decision"] != "pending" or row["state"] != "awaiting_approval":
                raise DistributedError("approval_not_pending", "Approval is no longer pending.", 409)
            if approval["expires_at"] <= timestamp:
                connection.execute(
                    "UPDATE production_task_approvals SET decision = 'expired', decided_at = ? WHERE approval_id = ?",
                    (timestamp, approval_id),
                )
                self._transition(
                    connection, row, None, "timed_out", {"approval_id": approval_id}, timestamp,
                    failure_code="approval_expired", failure_message="Plan approval expired before a decision.",
                )
                self._release_contract(connection, row["task_id"], "failed", timestamp)
                return "expired"
            if not hmac.compare_digest(approval["plan_digest"], expected_plan_digest or ""):
                raise DistributedError("approval_plan_mismatch", "The presented plan differs from the pending plan.", 409)
            self._require_plan_integrity(row)
            if decision == "approved":
                self._require_live_source(connection, row, timestamp, pre_admission=True)
                self._require_policy_and_target(row)
                authority = self._authority_document(row, approval["scope_digest"])
                if not hmac.compare_digest(digest_json(authority), approval["authority_digest"]):
                    raise DistributedError("approval_authority_changed", "Task authority changed after the approval request.", 409)
            connection.execute(
                "UPDATE production_task_approvals SET decision = ?, decided_at = ?, decided_by = ?, "
                "decision_key = ? WHERE approval_id = ? AND decision = 'pending'",
                (decision, timestamp, principal, decision_key, approval_id),
            )
            if decision == "approved":
                self._transition(connection, row, None, "approved", {"approval_id": approval_id}, timestamp)
            else:
                self._transition(
                    connection, row, None, "denied", {"approval_id": approval_id}, timestamp,
                    failure_code="plan_denied", failure_message="The operator denied the plan.",
                )
                self._release_contract(connection, row["task_id"], "cancelled", timestamp)
        return decision

    def confirm_route(self, owner: TaskOwner, current_route: dict[str, Any], *, now: int | None = None) -> None:
        """Refuse execution when fresh routing differs from the approved route."""
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("approved", *EXECUTION_STATES))
            try:
                fresh = route_digest(current_route)
            except ValueError as exc:
                raise DistributedError("task_route_changed", "Current model route is invalid.", 409) from exc
            if not hmac.compare_digest(fresh, row["route_digest"] or ""):
                raise DistributedError("task_route_changed", "Model route changed after plan approval.", 409)

    # -- admission and execution ---------------------------------------------------------

    def admit(self, owner: TaskOwner, *, now: int | None = None) -> str:
        """Acquire the single execution slot and persist production Broker authority."""
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("approved",))
            if self._cancel_requested(connection, row["task_id"]):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            approval = self._live_authority(connection, row, timestamp, pre_admission=True)
            command = self._command_record(connection, row["task_id"], "execute")
            if command is None and self._command_record(connection, row["task_id"], "reserve_execution") is not None:
                raise DistributedError("task_execution_missing", "No execution request is recorded.", 409)
            if command is not None:
                if command["state_version"] > row["state_version"]:
                    raise DistributedError("task_record_invalid", "Task command version is invalid.", 409)
                self._require_execution_reservation(
                    connection, row["task_id"], approval,
                    self._command_details(command["detail_json"], "execute")["key_digest"],
                    before_version=command["state_version"],
                )
            slot = connection.execute(
                "SELECT s.task_id, t.state FROM production_execution_slot s "
                "JOIN production_tasks t USING(task_id) WHERE s.slot = 1",
            ).fetchone()
            if slot is not None and slot["task_id"] != row["task_id"] and slot["state"] not in SLOT_RELEASING_STATES:
                raise DistributedError("execution_slot_busy", "Another production task owns the execution slot.", 409)
            contract = connection.execute(
                "SELECT state FROM distributed_tasks WHERE task_id = ?", (row["task_id"],),
            ).fetchone()
            if contract is None or contract["state"] != "not_enabled":
                raise DistributedError("task_not_authorizable", "Task contract is not admissible.", 409)
            scope = json.loads(approval["scope_json"])
            approved_image_profile = json.loads(approval["authority_json"])["image_profile_id"]
            allocation_id = secrets.token_hex(16)
            approval_digest = digest_json({
                "approval_id": approval["approval_id"], "authority_digest": approval["authority_digest"],
                "scope_digest": approval["scope_digest"], "decision": approval["decision"],
                "decided_at": approval["decided_at"], "decided_by": approval["decided_by"],
            })
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("approved",))
            self._require_live_source(connection, row, timestamp, pre_admission=True)
            if approval["expires_at"] <= timestamp:
                raise DistributedError("approval_expired", "Plan approval expired.", 403)
            # The approval bounds the decision-to-admission window; execution authority is fixed here.
            execution_expires_at = timestamp + self.execution_ttl_seconds
            connection.execute(
                "INSERT INTO production_execution_slot(slot, task_id, acquired_at) VALUES (1, ?, ?) "
                "ON CONFLICT(slot) DO UPDATE SET task_id = excluded.task_id, acquired_at = excluded.acquired_at",
                (row["task_id"], timestamp),
            )
            connection.execute(
                "INSERT INTO broker_task_authorizations "
                "(task_id, project_id, snapshot_id, snapshot_digest, allocation_id, target_id, "
                "plan_id, plan_digest, policy_id, policy_version, decision_digest, approval_id, "
                "approval_digest, image_digest, image_profile_id, resource_profile_id, "
                "allowed_operations_json, authorization_kind, authorized_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["task_id"], row["project_id"], row["snapshot_id"], row["manifest_digest"],
                    allocation_id, row["target_id"], row["plan_id"],
                    row["plan_digest"], row["policy_fingerprint"][:32], row["policy_version"],
                    approval["authority_digest"], approval["approval_id"], approval_digest,
                    row["image_digest"], approved_image_profile, row["resource_profile"],
                    canonical_json(sorted(scope["kinds"])).decode("utf-8"),
                    PRODUCTION_AUTHORIZATION_KIND, timestamp, execution_expires_at,
                ),
            )
            lease_token = secrets.token_urlsafe(32)
            connection.execute(
                "INSERT INTO broker_task_leases (task_id, generation, fencing_token, fencing_token_hash, "
                "allocation_id, issued_at, expires_at) VALUES (?, 1, ?, ?, ?, ?, ?)",
                (
                    row["task_id"], lease_token, hashlib.sha256(lease_token.encode("ascii")).hexdigest(),
                    allocation_id, timestamp, execution_expires_at,
                ),
            )
            connection.execute(
                "UPDATE distributed_tasks SET state = 'queued', execution_target = ?, fencing_generation = 1, "
                "approval_reference = ?, updated_at = ? WHERE task_id = ? AND state = 'not_enabled'",
                (row["target_id"], approval["approval_id"], timestamp, row["task_id"]),
            )
            self._transition(connection, row, owner, "admitted", {"allocation_id": allocation_id}, timestamp)
        return allocation_id

    def advance(
        self,
        owner: TaskOwner,
        to_state: str,
        *,
        checkpoint: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        """Move an admitted task between execution states under live authority."""
        if to_state not in {"executing", "verifying", "repairing", "reviewing", "collecting"}:
            raise DistributedError("task_transition_invalid", "Execution transition is invalid.", 409)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES - {"cleanup"}))
            self._live_authority(connection, row, timestamp, pre_admission=False)
            fields = {}
            if checkpoint is not None:
                fields["checkpoint_json"] = _bounded_json(checkpoint, MAX_CHECKPOINT_BYTES, "checkpoint")
            self._transition(connection, row, owner, to_state, detail or {}, timestamp, **fields)

    def save_checkpoint(self, owner: TaskOwner, checkpoint: dict[str, Any], *, now: int | None = None) -> None:
        serialized = _bounded_json(checkpoint, MAX_CHECKPOINT_BYTES, "checkpoint")
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(PRE_ADMISSION_STATES | EXECUTION_STATES))
            version = row["state_version"] + 1
            cursor = connection.execute(
                "UPDATE production_tasks SET checkpoint_json = ?, state_version = ?, updated_at = ? "
                "WHERE task_id = ? AND state_version = ?",
                (serialized, version, timestamp, owner.task_id, row["state_version"]),
            )
            if cursor.rowcount != 1:
                raise DistributedError("task_state_conflict", "Task state changed concurrently.", 409)
            self._event(connection, owner.task_id, version, row["state"], row["state"], owner.generation, {}, timestamp)

    def begin_cleanup(
        self,
        owner: TaskOwner,
        outcome: str,
        *,
        failure_code: str | None = None,
        failure_message: str | None = None,
        result: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        """Enter cleanup; cleanup is allowed even after the plan approval was invalidated."""
        if outcome not in CLEANUP_OUTCOMES:
            raise DistributedError("task_transition_invalid", "Cleanup outcome is invalid.", 422)
        if failure_code is not None and not _CODE.fullmatch(failure_code):
            raise DistributedError("task_transition_invalid", "Failure code is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES - {"cleanup"}))
            if outcome == "completed" and self._cancel_requested(connection, row["task_id"]):
                outcome = "cancelled"
                failure_code = "task_cancelled"
                failure_message = "Task was cancelled."
                result = None
            fields: dict[str, Any] = {}
            if result is not None:
                serialized = _bounded_json(result, MAX_RESULT_BYTES, "result")
                fields["result_json"] = serialized
                fields["result_digest"] = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
            if failure_code is not None:
                fields["failure_code"] = failure_code
                fields["failure_message"] = (failure_message or failure_code)[:1024]
            self._transition(connection, row, owner, "cleanup", {"outcome": outcome}, timestamp, **fields)

    def finish(self, owner: TaskOwner, *, now: int | None = None) -> str:
        """Record the final outcome only after Broker cleanup evidence is durable."""
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, ("cleanup",))
            event = connection.execute(
                "SELECT detail_json FROM production_task_events WHERE task_id = ? "
                "AND to_state = 'cleanup' AND from_state != 'cleanup' "
                "ORDER BY state_version DESC LIMIT 1",
                (row["task_id"],),
            ).fetchone()
            try:
                details = json.loads(event["detail_json"]) if event is not None else None
            except (TypeError, ValueError, RecursionError) as exc:
                raise DistributedError("task_cleanup_unresolved", "Cleanup outcome is invalid.", 409) from exc
            if (
                not isinstance(details, dict) or set(details) != {"outcome"}
                or not isinstance(details["outcome"], str)
                or details["outcome"] not in CLEANUP_OUTCOMES
                or canonical_json(details).decode("utf-8") != event["detail_json"]
            ):
                raise DistributedError("task_cleanup_unresolved", "Cleanup outcome is missing.", 409)
            outcome = details["outcome"]
            unresolved = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND state IN ('intent', 'claimed', 'dispatched', 'uncertain')",
                (row["task_id"],),
            ).fetchone()["count"]
            if unresolved:
                raise DistributedError("task_cleanup_unresolved", "A Broker operation outcome is unresolved.", 409)
            started = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND kind IN ('prepare', 'start') AND state = 'completed'",
                (row["task_id"],),
            ).fetchone()["count"]
            removed = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND kind = 'remove' AND state = 'completed'",
                (row["task_id"],),
            ).fetchone()["count"]
            if started and not removed:
                raise DistributedError("task_cleanup_unresolved", "Broker allocation removal is not proven.", 409)
            if outcome == "completed" and row["result_json"] is None:
                raise DistributedError("task_result_missing", "A completed task requires a recorded result.", 409)
            self._transition(connection, row, owner, outcome, {"cleanup_proven": True}, timestamp)
            self._close_broker_authority(connection, row["task_id"], timestamp)
            self._release_contract(connection, row["task_id"], "completed" if outcome == "completed" else (
                "cancelled" if outcome == "cancelled" else "failed"), timestamp)
            self._release_slot(connection, row["task_id"])
        return outcome

    def mark_uncertain(
        self, owner: TaskOwner, code: str, message: str, *, now: int | None = None,
    ) -> None:
        """Hold the slot and stop issuing claims when ownership or cleanup is unresolved."""
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES))
            self._transition(
                connection, row, owner, "uncertain", {"code": code}, timestamp,
                failure_code=code if _CODE.fullmatch(code) else "execution_uncertain",
                failure_message=message[:1024],
            )
            self._close_broker_authority(connection, row["task_id"], timestamp)

    def fail_before_admission(
        self,
        owner: TaskOwner,
        outcome: str,
        code: str,
        message: str,
        *,
        now: int | None = None,
    ) -> None:
        if outcome not in {"failed", "cancelled", "timed_out"} or not _CODE.fullmatch(code):
            raise DistributedError("task_transition_invalid", "Pre-admission outcome is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(PRE_ADMISSION_STATES))
            if row["failure_code"] == "worker_cleanup_unresolved":
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            if self._cancel_requested(connection, row["task_id"]):
                outcome, code, message = "cancelled", "task_cancelled", "Task was cancelled."
            connection.execute(
                "UPDATE production_task_approvals SET decision = 'revoked', decided_at = ? "
                "WHERE task_id = ? AND decision IN ('pending', 'approved')",
                (timestamp, row["task_id"]),
            )
            self._transition(
                connection, row, owner, outcome, {"code": code}, timestamp,
                failure_code=code, failure_message=message[:1024],
            )
            self._release_contract(connection, row["task_id"], "cancelled" if outcome == "cancelled" else "failed", timestamp)

    def mark_pre_admission_worker_unresolved(self, owner: TaskOwner, *, now: int | None = None) -> None:
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, owner.task_id)
            if row["state"] not in PRE_ADMISSION_STATES:
                raise DistributedError("task_state_invalid", "Task is not in a pre-admission state.", 409)
            if row["failure_code"] == "worker_cleanup_unresolved":
                return
            self._record_unresolved_worker(connection, row, timestamp)

    def _record_unresolved_worker(self, connection: sqlite3.Connection, row: sqlite3.Row, timestamp: int) -> None:
        version = row["state_version"] + 1
        connection.execute(
            "UPDATE production_tasks SET state_version = ?, revoked_at = coalesce(revoked_at, ?), "
            "failure_code = 'worker_cleanup_unresolved', failure_message = ?, updated_at = ? WHERE task_id = ?",
            (version, timestamp, "Snapshot worker cleanup is not proven.", timestamp, row["task_id"]),
        )
        connection.execute(
            "UPDATE production_task_approvals SET decision = 'revoked', decided_at = ? "
            "WHERE task_id = ? AND decision IN ('pending', 'approved')",
            (timestamp, row["task_id"]),
        )
        self._close_broker_authority(connection, row["task_id"], timestamp)
        self._event(
            connection, row["task_id"], version, row["state"], row["state"], row["owner_generation"],
            {"code": "worker_cleanup_unresolved"}, timestamp,
        )

    def _settle_pre_admission_worker(
        self, owner: TaskOwner, evidence: dict[str, Any], *, now: int | None = None,
    ) -> None:
        """Settle a fenced task only while its retained worker lease is held by the caller."""
        identity = evidence.get("identity")
        if (
            set(evidence) != {"identity", "returncode", "pidfd_exit_observed", "reaped"}
            or evidence["pidfd_exit_observed"] is not True or evidence["reaped"] is not True
            or type(evidence["returncode"]) is not int or not isinstance(identity, dict)
            or set(identity) != {"pid", "start_ticks", "boot_id", "pid_namespace"}
            or type(identity["pid"]) is not int or identity["pid"] <= 0
            or type(identity["start_ticks"]) is not int or identity["start_ticks"] < 0
            or not isinstance(identity["boot_id"], str) or not identity["boot_id"]
            or type(identity["pid_namespace"]) is not int or identity["pid_namespace"] <= 0
        ):
            raise DistributedError("worker_custody_unavailable", "Worker termination evidence is invalid.", 409)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, owner.task_id)
            if row["state"] not in PRE_ADMISSION_STATES or row["failure_code"] != "worker_cleanup_unresolved":
                raise DistributedError("worker_custody_unavailable", "Task does not have unresolved worker custody.", 409)
            if row["owner_id"] is not None and row["owner_expires_at"] is not None and row["owner_expires_at"] > timestamp:
                raise DistributedError("task_owner_conflict", "Task still has a live owner.", 409)
            same_owner = row["owner_generation"] == owner.generation and (
                row["owner_id"] is None or row["owner_id"] == owner.owner_id
            )
            fenced_owner = row["owner_generation"] == owner.generation + 1 and row["owner_id"] is None
            if not (same_owner or fenced_owner):
                raise DistributedError("worker_custody_unavailable", "Worker custody does not match the task.", 409)
            if connection.execute(
                "SELECT 1 FROM production_execution_slot WHERE task_id = ? "
                "UNION ALL SELECT 1 FROM production_task_operations WHERE task_id = ? "
                "UNION ALL SELECT 1 FROM broker_task_authorizations WHERE task_id = ? LIMIT 1",
                (owner.task_id, owner.task_id, owner.task_id),
            ).fetchone() is not None:
                raise DistributedError("worker_custody_unavailable", "Task may have Broker execution authority.", 409)
            connection.execute(
                "UPDATE production_tasks SET owner_id = NULL, owner_expires_at = NULL, "
                "owner_generation = owner_generation + 1 WHERE task_id = ?",
                (owner.task_id,),
            )
            row = self._task(connection, owner.task_id)
            self._transition(
                connection, row, None, "failed", {"code": "worker_custody_reaped", "worker": evidence}, timestamp,
                failure_code="worker_custody_reaped",
                failure_message="Snapshot worker termination and reaping were verified; the task was not replayed.",
            )
            self._release_contract(connection, owner.task_id, "failed", timestamp)

    def revoke_task(self, task_id: str, code: str = "task_revoked", *, now: int | None = None) -> None:
        """Revoke all task authority; pre-admission tasks are cancelled immediately."""
        if not _CODE.fullmatch(code):
            raise DistributedError("task_transition_invalid", "Revocation code is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, task_id)
            connection.execute(
                "UPDATE production_tasks SET revoked_at = coalesce(revoked_at, ?), updated_at = ? WHERE task_id = ?",
                (timestamp, timestamp, task_id),
            )
            connection.execute(
                "UPDATE production_task_approvals SET decision = 'revoked', decided_at = ? "
                "WHERE task_id = ? AND decision IN ('pending', 'approved')",
                (timestamp, task_id),
            )
            self._close_broker_authority(connection, task_id, timestamp)
            if (row["state"] in PRE_ADMISSION_STATES and row["owner_id"] is None
                    and row["failure_code"] != "worker_cleanup_unresolved"):
                self._transition(
                    connection, row, None, "cancelled", {"code": code}, timestamp,
                    failure_code=code, failure_message="Task authority was revoked.",
                )
                self._release_contract(connection, task_id, "cancelled", timestamp)

    def request_command(
        self, task_id: str, principal_token_hash: str, command: str, idempotency_key: str,
        *, expected_state_version: int | None = None, now: int | None = None,
    ) -> bool:
        """Record one browser lifecycle request; return True only for a new request."""
        principal = principal_digest(principal_token_hash)
        if command not in {"prepare", "reserve_execution", "execute", "cancel"} or not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
            raise DistributedError("task_request_invalid", "Task command or idempotency key is invalid.", 422)
        if command == "reserve_execution":
            if type(expected_state_version) is not int or not 1 <= expected_state_version <= 2**53 - 1:
                raise DistributedError("task_request_invalid", "Task state version is invalid.", 422)
        elif expected_state_version is not None:
            raise DistributedError("task_request_invalid", "Task state version is not permitted.", 422)
        key = f"task-command:{task_id}:{command}"
        key_digest = hashlib.sha256(idempotency_key.encode("ascii")).hexdigest()
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, task_id)
            if not hmac.compare_digest(row["principal_digest"], principal):
                raise DistributedError("task_not_found", "Production task was not found.", 404)
            previous = self._command_record(connection, task_id, command)
            if previous is not None:
                if previous["state_version"] > row["state_version"]:
                    raise DistributedError("task_record_invalid", "Task command version is invalid.", 409)
                if not hmac.compare_digest(
                    self._command_details(previous["detail_json"], command)["key_digest"], key_digest,
                ) or (command == "reserve_execution" and previous["state_version"] - 1 != expected_state_version):
                    raise DistributedError("idempotency_conflict", "Task command was already requested.", 409)
                if command == "execute" and not hmac.compare_digest(
                    self._execution_reservation(
                        connection, task_id, before_version=previous["state_version"],
                    )["key_digest"], key_digest,
                ):
                    raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409)
                if command in {"reserve_execution", "execute"} and row["state"] == "approved":
                    approval = self._live_authority(connection, row, timestamp, pre_admission=True)
                    self._require_execution_reservation(
                        connection, task_id, approval, key_digest,
                        before_version=previous["state_version"] if command == "execute" else None,
                    )
                return False
            allowed = {
                "prepare": frozenset({"created", "snapshot_bound", "context_ready", "planned"}),
                "reserve_execution": frozenset({"approved"}),
                "execute": frozenset({"approved"}),
                "cancel": PRE_ADMISSION_STATES | (EXECUTION_STATES - {"cleanup"}),
            }
            if row["state"] not in allowed[command]:
                raise DistributedError("task_state_invalid", "Task state does not permit this command.", 409)
            if command == "reserve_execution" and row["state_version"] != expected_state_version:
                raise DistributedError("task_state_conflict", "Displayed task state changed before reservation.", 409)
            if command != "cancel" and row["failure_code"] == "worker_cleanup_unresolved":
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            if command != "cancel" and self._cancel_requested(connection, task_id):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            if command == "reserve_execution" and connection.execute(
                "SELECT 1 FROM production_task_events WHERE event_key = ?",
                (f"task-command:{task_id}:execute",),
            ).fetchone() is not None:
                raise DistributedError(
                    "task_execution_already_requested", "An earlier execution request cannot be reserved.", 409,
                )
            detail = {"command": command, "key_digest": key_digest}
            if command in {"reserve_execution", "execute"}:
                approval = self._live_authority(connection, row, timestamp, pre_admission=True)
                if command == "reserve_execution":
                    detail.update({
                        "approval_id": approval["approval_id"], "plan_digest": approval["plan_digest"],
                        "authority_digest": approval["authority_digest"],
                    })
                else:
                    self._require_execution_reservation(
                        connection, task_id, approval, key_digest, before_version=row["state_version"] + 1,
                    )
            version = row["state_version"] + 1
            cursor = connection.execute(
                "UPDATE production_tasks SET state_version = ?, updated_at = ? WHERE task_id = ? AND state_version = ?",
                (version, timestamp, task_id, row["state_version"]),
            )
            if cursor.rowcount != 1:
                raise DistributedError("task_state_conflict", "Task state changed concurrently.", 409)
            self._event(
                connection, task_id, version, row["state"], row["state"], row["owner_generation"],
                detail, timestamp, event_key=key,
            )
            if command == "cancel" and row["state"] in PRE_ADMISSION_STATES:
                connection.execute(
                    "UPDATE production_tasks SET revoked_at = coalesce(revoked_at, ?) WHERE task_id = ?",
                    (timestamp, task_id),
                )
                connection.execute(
                    "UPDATE production_task_approvals SET decision = 'revoked', decided_at = ? "
                    "WHERE task_id = ? AND decision IN ('pending', 'approved')",
                    (timestamp, task_id),
                )
                self._close_broker_authority(connection, task_id, timestamp)
                self._settle_queued_cancellation(connection, self._task(connection, task_id), timestamp)
            return True

    @staticmethod
    def _command_record(connection: sqlite3.Connection, task_id: str, command: str) -> sqlite3.Row | None:
        previous = connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, min(previous, MAX_COMMAND_SQLITE_BYTES))
        try:
            result = connection.execute(
                "SELECT task_id, state_version, detail_json FROM production_task_events WHERE event_key = ?",
                (f"task-command:{task_id}:{command}",),
            ).fetchone()
            if result is not None and (
                result["task_id"] != task_id
                or type(result["state_version"]) is not int or result["state_version"] < 1
            ):
                raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409)
            return result
        except sqlite3.DataError as exc:
            if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
                raise
            raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409) from exc
        finally:
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, previous)

    @staticmethod
    def _command_details(raw: object, command: str) -> dict[str, str]:
        if not isinstance(raw, str) or len(raw) > 512:
            raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409)
        try:
            detail = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409) from exc
        expected = {"command", "key_digest"}
        if command == "reserve_execution":
            expected |= {"approval_id", "plan_digest", "authority_digest"}
        if (
            not isinstance(detail, dict) or set(detail) != expected
            or detail["command"] != command or not isinstance(detail["key_digest"], str)
            or not _HASH.fullmatch(detail["key_digest"])
            or (command == "reserve_execution" and (
                not isinstance(detail["approval_id"], str) or not _ID.fullmatch(detail["approval_id"])
                or not isinstance(detail["plan_digest"], str) or not _HASH.fullmatch(detail["plan_digest"])
                or not isinstance(detail["authority_digest"], str) or not _HASH.fullmatch(detail["authority_digest"])
            ))
            or canonical_json(detail).decode("utf-8") != raw
        ):
            raise DistributedError("task_record_invalid", "Task command record failed integrity checks.", 409)
        return detail

    @classmethod
    def _execution_reservation(
        cls, connection: sqlite3.Connection, task_id: str, *, before_version: int | None = None,
        latest_version: int | None = None,
    ) -> dict[str, str]:
        reservation = cls._command_record(connection, task_id, "reserve_execution")
        if reservation is None:
            raise DistributedError(
                "task_execution_reservation_missing", "Execution must be reserved before dispatch.", 409,
            )
        if (
            before_version is not None and (
                type(before_version) is not int or reservation["state_version"] >= before_version
            )
        ) or (latest_version is not None and reservation["state_version"] > latest_version):
            raise DistributedError("task_record_invalid", "Execution reservation order is invalid.", 409)
        return cls._command_details(reservation["detail_json"], "reserve_execution")

    @classmethod
    def _require_execution_reservation(
        cls, connection: sqlite3.Connection, task_id: str, approval: sqlite3.Row, key_digest: str,
        *, before_version: int | None = None,
    ) -> None:
        detail = cls._execution_reservation(connection, task_id, before_version=before_version)
        if not hmac.compare_digest(detail["key_digest"], key_digest):
            raise DistributedError("idempotency_conflict", "Execution reservation uses another key.", 409)
        if any(not hmac.compare_digest(detail[field], approval[field])
               for field in ("approval_id", "plan_digest", "authority_digest")):
            raise DistributedError(
                "task_execution_reservation_stale", "Execution reservation belongs to a different approval.", 409,
            )

    def validate_queued_execution(
        self, task_id: str, *, owner: TaskOwner | None = None, required: bool = True,
    ) -> bool:
        with self._transaction() as connection:
            timestamp = _now(None)
            if owner is not None and owner.task_id != task_id:
                raise DistributedError("task_owner_invalid", "Task owner identity is invalid.", 422)
            row = self._task(connection, task_id)
            command = self._command_record(connection, task_id, "execute")
            if command is None:
                if required or self._command_record(connection, task_id, "reserve_execution") is not None:
                    raise DistributedError("task_execution_missing", "No execution request is recorded.", 409)
                return False
            if owner is not None:
                row = self._owned(connection, owner, timestamp, ("approved",))
            if command["state_version"] > row["state_version"]:
                raise DistributedError("task_record_invalid", "Task command version is invalid.", 409)
            if row["state"] != "approved":
                raise DistributedError("task_not_approved", "Only an approved task can be admitted.", 409)
            if row["failure_code"] == "worker_cleanup_unresolved":
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            if self._cancel_requested(connection, task_id):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            approval = self._live_authority(connection, row, timestamp, pre_admission=True)
            self._require_execution_reservation(
                connection, task_id, approval, self._command_details(command["detail_json"], "execute")["key_digest"],
                before_version=command["state_version"],
            )
            return True

    def _settle_queued_cancellation(
        self, connection: sqlite3.Connection, row: sqlite3.Row, timestamp: int,
    ) -> bool:
        if (
            row["state"] not in PRE_ADMISSION_STATES or row["owner_id"] is not None
            or row["owner_expires_at"] is not None or row["failure_code"] == "worker_cleanup_unresolved"
            or connection.execute(
                "SELECT 1 FROM production_execution_slot WHERE task_id = ?", (row["task_id"],),
            ).fetchone() is not None
        ):
            return False
        events = {
            item["event_key"].rsplit(":", 1)[-1]: item["owner_generation"]
            for item in connection.execute(
                "SELECT event_key, owner_generation FROM production_task_events WHERE event_key IN (?, ?, ?)",
                tuple(f"task-command:{row['task_id']}:{command}" for command in ("prepare", "execute", "cancel")),
            )
        }
        generation = row["owner_generation"]
        if events.get("cancel") != generation:
            return False
        if "execute" in events:
            never_started = events["execute"] == generation
        elif row["state"] in {"awaiting_approval", "approved"}:
            never_started = True
        elif "prepare" in events:
            never_started = events["prepare"] == generation
        else:
            never_started = generation == 0
        if not never_started:
            return False
        connection.execute(
            "UPDATE production_tasks SET revoked_at = coalesce(revoked_at, ?) WHERE task_id = ?",
            (timestamp, row["task_id"]),
        )
        connection.execute(
            "UPDATE production_task_approvals SET decision = 'revoked', decided_at = ? "
            "WHERE task_id = ? AND decision IN ('pending', 'approved')",
            (timestamp, row["task_id"]),
        )
        self._close_broker_authority(connection, row["task_id"], timestamp)
        self._transition(
            connection, row, None, "cancelled", {"code": "task_cancelled"}, timestamp,
            failure_code="task_cancelled", failure_message="Task authority was revoked.",
        )
        self._release_contract(connection, row["task_id"], "cancelled", timestamp)
        return True

    # -- Broker operation journal ------------------------------------------------------

    def begin_operation(
        self,
        owner: TaskOwner,
        operation_id: str,
        kind: str,
        arguments: dict[str, Any],
        *,
        step_id: str | None = None,
        now: int | None = None,
    ) -> str:
        if not _ID.fullmatch(operation_id) or kind not in PRODUCTION_BROKER_KINDS:
            raise DistributedError("broker_operation_denied", "Operation is not representable in production.", 403)
        try:
            validated = validate_operation(kind, arguments)
        except BrokerError as exc:
            raise DistributedError("broker_operation_denied", "Operation arguments are invalid.", 422) from exc
        arguments_digest = digest_json(validated)
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES))
            if kind != "remove" and self._cancel_requested(connection, row["task_id"]):
                raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
            approval = self._live_authority(connection, row, timestamp, pre_admission=False)
            refusal = operation_in_scope(json.loads(approval["scope_json"]), row["state"], kind, validated)
            if refusal is not None:
                raise DistributedError(refusal, "Operation is outside the approved task scope.", 403)
            if connection.execute(
                "SELECT 1 FROM production_task_operations WHERE task_id = ? AND state IN "
                "('intent', 'claimed', 'dispatched', 'uncertain')",
                (row["task_id"],),
            ).fetchone():
                raise DistributedError("broker_operation_in_flight", "Another task operation is unresolved.", 409)
            sequence = connection.execute(
                "SELECT coalesce(max(sequence), 0) + 1 AS next FROM production_task_operations WHERE task_id = ?",
                (row["task_id"],),
            ).fetchone()["next"]
            if sequence > MAX_OPERATIONS_PER_TASK:
                raise DistributedError("task_operation_budget", "Task operation budget is exhausted.", 429)
            connection.execute(
                "INSERT INTO production_task_operations(operation_id, task_id, sequence, kind, "
                "arguments_digest, step_id, owner_generation, state, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'intent', ?, ?)",
                (
                    operation_id, row["task_id"], sequence, kind, arguments_digest, step_id,
                    owner.generation, timestamp, timestamp,
                ),
            )
        return arguments_digest

    def mark_operation(
        self,
        owner: TaskOwner,
        operation_id: str,
        state: str,
        *,
        result_digest: str | None = None,
        error_code: str | None = None,
        now: int | None = None,
    ) -> None:
        allowed_from = {
            "dispatched": ("claimed",),
            "completed": ("dispatched",),
            "failed": ("intent", "claimed", "dispatched"),
            "refused": ("intent", "claimed", "dispatched"),
            "uncertain": ("intent", "claimed", "dispatched"),
        }.get(state)
        if allowed_from is None:
            raise DistributedError("broker_operation_state_invalid", "Operation state is invalid.", 422)
        with self._transaction() as connection:
            timestamp = _now(now)
            # Outcome recording must not depend on live approval; cleanup and uncertainty are still recorded.
            self._owned(connection, owner, timestamp, tuple(EXECUTION_STATES))
            placeholders = ", ".join("?" for _ in allowed_from)
            cursor = connection.execute(
                f"UPDATE production_task_operations SET state = ?, result_digest = coalesce(?, result_digest), "
                f"error_code = coalesce(?, error_code), updated_at = ? WHERE operation_id = ? AND task_id = ? "
                f"AND owner_generation = ? AND state IN ({placeholders})",
                (state, result_digest, error_code, timestamp, operation_id, owner.task_id, owner.generation, *allowed_from),
            )
            if cursor.rowcount != 1:
                raise DistributedError("broker_operation_state_invalid", "Operation transition is not permitted.", 409)

    def operation_state(self, operation_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM production_task_operations WHERE operation_id = ?", (operation_id,),
            ).fetchone()
        return None if row is None else dict(row)

    def check_broker_operation(
        self,
        connection: sqlite3.Connection,
        *,
        task_id: str,
        operation_id: str,
        kind: str,
        arguments_digest: str,
        arguments: dict[str, Any] | None,
        claim_id: str | None,
        phase: str,
        now: int,
    ) -> None:
        """Called inside CoreBrokerAuthority transactions for production authorizations."""
        row = self._task(connection, task_id)
        operation = connection.execute(
            "SELECT * FROM production_task_operations WHERE operation_id = ? AND task_id = ?",
            (operation_id, task_id),
        ).fetchone()
        if (
            operation is None or operation["kind"] != kind
            or not hmac.compare_digest(operation["arguments_digest"], arguments_digest)
            or operation["owner_generation"] != row["owner_generation"]
            or row["owner_id"] is None or row["owner_expires_at"] is None or row["owner_expires_at"] <= now
        ):
            raise DistributedError("broker_operation_unjournaled", "Operation is not bound to the current task owner.", 409)
        if phase == "issue":
            if operation["state"] != "intent":
                raise DistributedError("broker_operation_replayed", "Operation intent was already claimed.", 409)
        elif operation["state"] not in {"claimed", "dispatched"} or operation["claim_id"] != claim_id:
            raise DistributedError("broker_operation_state_invalid", "Operation is not dispatchable.", 409)
        if row["state"] not in EXECUTION_STATES:
            raise DistributedError("task_not_executing", "Task is not in an execution state.", 409)
        if kind != "remove" and phase != "result" and self._cancel_requested(connection, task_id):
            raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
        approval = self._live_authority(connection, row, now, pre_admission=False)
        if arguments is not None:
            refusal = operation_in_scope(json.loads(approval["scope_json"]), row["state"], kind, arguments)
            if refusal is not None:
                raise DistributedError(refusal, "Operation is outside the approved task scope.", 403)

    @staticmethod
    def bind_claim(connection: sqlite3.Connection, operation_id: str, claim_id: str, now: int) -> None:
        cursor = connection.execute(
            "UPDATE production_task_operations SET state = 'claimed', claim_id = ?, updated_at = ? "
            "WHERE operation_id = ? AND state = 'intent'",
            (claim_id, now, operation_id),
        )
        if cursor.rowcount != 1:
            raise DistributedError("broker_operation_replayed", "Operation intent was already claimed.", 409)

    # -- recovery ------------------------------------------------------------------------

    def recover_after_restart(self, *, now: int | None = None) -> dict[str, list[str]]:
        """Recover tasks whose owner lease lapsed (restart or abandoned run). Never replays work.

        Tasks with a live owner lease are skipped, so concurrent Core processes and periodic sweeps
        cannot fence an active owner. Run it again after the lease of a crashed process expires.
        """
        report: dict[str, list[str]] = {
            "uncertain": [], "interrupted": [], "resumable": [], "owned": [], "cancelled": [],
        }
        with self._transaction() as connection:
            timestamp = _now(now)
            rows = connection.execute(
                "SELECT * FROM production_tasks WHERE state NOT IN ({})".format(
                    ", ".join(f"'{state}'" for state in sorted(TERMINAL_STATES)),
                ),
            ).fetchall()
            live = [
                row for row in rows
                if row["owner_id"] is not None and row["owner_expires_at"] is not None
                and row["owner_expires_at"] > timestamp
            ]
            report["owned"] = sorted(row["task_id"] for row in live)
            rows = [row for row in rows if row not in live]
            for row in rows:
                task_id = row["task_id"]
                if row["state"] not in EXECUTION_STATES and row["owner_id"] is None:
                    if self._settle_queued_cancellation(connection, row, timestamp):
                        report["cancelled"].append(task_id)
                        continue
                    report["resumable"].append(task_id)
                    continue
                had_owner = row["owner_id"] is not None
                connection.execute(
                    "UPDATE production_task_operations SET state = 'refused', error_code = 'restart_before_claim', "
                    "updated_at = ? WHERE task_id = ? AND state = 'intent'",
                    (timestamp, task_id),
                )
                claimed = connection.execute(
                    "SELECT claim_id FROM production_task_operations WHERE task_id = ? AND state = 'claimed'",
                    (task_id,),
                ).fetchall()
                for item in claimed:
                    # Never sent; fence the signed claim so it can never be used later.
                    connection.execute(
                        "UPDATE broker_claims SET state = 'failed' WHERE claim_id = ? AND state = 'issued'",
                        (item["claim_id"],),
                    )
                    connection.execute(
                        "UPDATE broker_operation_provenance SET state = 'failed', updated_at = ? "
                        "WHERE claim_id = ? AND state = 'issued'",
                        (timestamp, item["claim_id"]),
                    )
                connection.execute(
                    "UPDATE production_task_operations SET state = 'failed', error_code = 'restart_before_dispatch', "
                    "updated_at = ? WHERE task_id = ? AND state = 'claimed'",
                    (timestamp, task_id),
                )
                dispatched = connection.execute(
                    "SELECT claim_id FROM production_task_operations WHERE task_id = ? AND state = 'dispatched'",
                    (task_id,),
                ).fetchall()
                for item in dispatched:
                    connection.execute(
                        "UPDATE broker_claims SET state = 'uncertain' WHERE claim_id = ? AND state IN ('issued', 'running')",
                        (item["claim_id"],),
                    )
                    connection.execute(
                        "UPDATE broker_operation_provenance SET state = 'uncertain', updated_at = ? "
                        "WHERE claim_id = ? AND state IN ('issued', 'running')",
                        (timestamp, item["claim_id"]),
                    )
                connection.execute(
                    "UPDATE production_task_operations SET state = 'uncertain', error_code = 'restart_after_dispatch', "
                    "updated_at = ? WHERE task_id = ? AND state = 'dispatched'",
                    (timestamp, task_id),
                )
                connection.execute(
                    "UPDATE production_tasks SET owner_id = NULL, owner_expires_at = NULL, "
                    "owner_generation = owner_generation + 1 WHERE task_id = ?",
                    (task_id,),
                )
                row = self._task(connection, task_id)
                if row["state"] not in EXECUTION_STATES:
                    if had_owner:
                        self._record_unresolved_worker(connection, row, timestamp)
                        report["interrupted"].append(task_id)
                        continue
                    report["resumable"].append(task_id)
                    continue
                effects = connection.execute(
                    "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                    "AND state IN ('dispatched', 'completed', 'uncertain', 'failed') "
                    "AND NOT (state = 'failed' AND error_code = 'restart_before_dispatch')",
                    (task_id,),
                ).fetchone()["count"]
                self._close_broker_authority(connection, task_id, timestamp)
                if not effects and row["state"] == "admitted":
                    # No Broker request ever left Core, so no allocation can exist.
                    self._transition(
                        connection, row, None, "interrupted", {"code": "restart_before_dispatch"}, timestamp,
                        failure_code="restart_before_dispatch",
                        failure_message="Core restarted before any Broker operation was dispatched.",
                    )
                    self._release_contract(connection, task_id, "failed", timestamp)
                    self._release_slot(connection, task_id)
                    report["interrupted"].append(task_id)
                else:
                    self._transition(
                        connection, row, None, "uncertain", {"code": "restart_execution_unresolved"}, timestamp,
                        failure_code="restart_execution_unresolved",
                        failure_message="Core restarted while Broker execution ownership was unresolved.",
                    )
                    report["uncertain"].append(task_id)
        return report

    def reconcile_uncertain(self, task_id: str, *, now: int | None = None) -> dict[str, Any]:
        """Operator reconciliation of an ``uncertain`` task from durable Core-recorded Broker evidence only.

        An unresolved operation is resolved only when Core durably recorded its Broker result under the
        same claim. Nothing is replayed. The task becomes ``failed`` (slot released) only when every
        operation is resolved and any Broker allocation has proven removal; otherwise it stays uncertain.
        """
        with self._transaction() as connection:
            timestamp = _now(now)
            row = self._task(connection, task_id)
            if row["state"] != "uncertain":
                raise DistributedError("task_not_uncertain", "Only an uncertain task can be reconciled.", 409)
            if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
                raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
            if row["owner_expires_at"] is not None and row["owner_expires_at"] > timestamp:
                raise DistributedError("task_owner_conflict", "Task still has a live owner.", 409)
            for operation in connection.execute(
                "SELECT operation_id, claim_id, kind, arguments_digest, error_code FROM production_task_operations "
                "WHERE task_id = ? AND state IN ('intent', 'claimed', 'dispatched', 'uncertain')",
                (task_id,),
            ).fetchall():
                if (
                    operation["claim_id"] is None or operation["kind"] not in _RECONCILABLE_KINDS
                    or operation["arguments_digest"] != _EMPTY_ARGUMENTS_DIGEST
                    or (operation["error_code"] or "").startswith("broker_result_")
                ):
                    # Adapter-rejected or argument-bearing results need Broker-side evidence, not Core records.
                    continue
                evidence = connection.execute(
                    "SELECT r.result_json, r.result_digest, c.claim_json, c.claim_digest FROM broker_task_results r "
                    "JOIN broker_claims c ON c.claim_id = r.claim_id WHERE r.claim_id = ? "
                    "AND r.operation_id = ? AND r.task_id = ? AND c.state = 'completed'",
                    (operation["claim_id"], operation["operation_id"], task_id),
                ).fetchone()
                result = _reconcilable_result(evidence, operation["kind"])
                if result is None:
                    continue
                connection.execute(
                    "UPDATE production_task_operations SET state = 'completed', result_digest = ?, "
                    "error_code = 'reconciled_from_broker_record', updated_at = ? WHERE operation_id = ?",
                    (hashlib.sha256(canonical_json(result)).hexdigest(), timestamp, operation["operation_id"]),
                )
            unresolved = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND state IN ('intent', 'claimed', 'dispatched', 'uncertain')",
                (task_id,),
            ).fetchone()["count"]
            started = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND kind IN ('prepare', 'start') AND state = 'completed'",
                (task_id,),
            ).fetchone()["count"]
            removed = connection.execute(
                "SELECT count(*) AS count FROM production_task_operations WHERE task_id = ? "
                "AND kind = 'remove' AND state = 'completed'",
                (task_id,),
            ).fetchone()["count"]
            if unresolved or (started and not removed):
                return {
                    "task_id": task_id, "state": "uncertain", "reconciled": False,
                    "unresolved_operations": unresolved, "removal_proven": bool(removed) or not started,
                }
            self._transition(connection, row, None, "failed", {
                "reconciled": True, "failure_code": row["failure_code"],
            }, timestamp)
            self._close_broker_authority(connection, task_id, timestamp)
            self._release_contract(connection, task_id, "failed", timestamp)
            self._release_slot(connection, task_id)
        return {"task_id": task_id, "state": "failed", "reconciled": True}

    def transaction(self):
        """Exclusive write transaction for callers that must commit with a task transition."""
        return self._transaction()

    def release_after_verified_removal(
        self, connection: sqlite3.Connection, task_id: str, detail: dict[str, Any], timestamp: int,
    ) -> None:
        """Phase 13F-D: settle an ``uncertain`` task after Broker-proven exact-allocation removal.

        The caller must already hold ``transaction()`` and must have verified Broker evidence. No
        unresolved work is replayed or adopted: it is recorded as failed and the slot is released.
        """
        row = self._task(connection, task_id)
        if row["state"] != "uncertain":
            raise DistributedError("task_not_uncertain", "Only an uncertain task can be reconciled.", 409)
        if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
            raise DistributedError("worker_cleanup_unresolved", "Snapshot worker cleanup is not proven.", 409)
        if row["owner_expires_at"] is not None and row["owner_expires_at"] > timestamp:
            raise DistributedError("task_owner_conflict", "Task still has a live owner.", 409)
        connection.execute(
            "UPDATE production_task_operations SET state = 'failed', "
            "error_code = 'reconciled_after_verified_removal', updated_at = ? "
            "WHERE task_id = ? AND state IN ('intent', 'claimed', 'dispatched', 'uncertain')",
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE broker_claims SET state = 'failed' WHERE task_id = ? AND state IN ('running', 'uncertain')",
            (task_id,),
        )
        connection.execute(
            "UPDATE broker_operation_provenance SET state = 'failed', updated_at = ? "
            "WHERE task_id = ? AND state IN ('running', 'uncertain')",
            (timestamp, task_id),
        )
        self._transition(connection, row, None, "failed", detail, timestamp)
        self._close_broker_authority(connection, task_id, timestamp)
        self._release_contract(connection, task_id, "failed", timestamp)
        self._release_slot(connection, task_id)

    # -- queries -------------------------------------------------------------------------

    def task(self, task_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = self._task(connection, task_id)
            approvals = connection.execute(
                "SELECT approval_id, plan_digest, scope_digest, authority_digest, decision, "
                "requested_at, expires_at, decided_at FROM production_task_approvals "
                "WHERE task_id = ? ORDER BY requested_at, rowid",
                (task_id,),
            ).fetchall()
        result = {key: row[key] for key in row.keys() if key != "creation_key"}
        result["approvals"] = [dict(item) for item in approvals]
        return result

    def scope(self, task_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            approval = connection.execute(
                "SELECT scope_json FROM production_task_approvals WHERE task_id = ? "
                "ORDER BY requested_at DESC, rowid DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        if approval is None:
            raise DistributedError("approval_not_found", "Task has no approval scope.", 404)
        return json.loads(approval["scope_json"])

    def events(self, task_id: str) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT state_version, from_state, to_state, owner_generation, detail_json, created_at "
                "FROM production_task_events WHERE task_id = ? ORDER BY state_version",
                (task_id,),
            ).fetchall()
        return [dict(item) for item in rows]

    def live_check(self, task_id: str, *, now: int | None = None) -> None:
        with self.database.connect() as connection:
            row = self._task(connection, task_id)
            timestamp = _now(now)
            self._live_authority(connection, row, timestamp, pre_admission=row["state"] in PRE_ADMISSION_STATES)

    # -- internals -----------------------------------------------------------------------

    def _transaction(self):
        return _Transaction(self.database)

    @staticmethod
    def _cancel_requested(connection: sqlite3.Connection, task_id: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM production_task_events WHERE event_key = ?",
            (f"task-command:{task_id}:cancel",),
        ).fetchone() is not None

    @staticmethod
    def _task(connection: sqlite3.Connection, task_id: str) -> sqlite3.Row:
        if not isinstance(task_id, str) or not _ID.fullmatch(task_id):
            raise DistributedError("task_not_found", "Production task was not found.", 404)
        row = connection.execute("SELECT * FROM production_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise DistributedError("task_not_found", "Production task was not found.", 404)
        return row

    def _owned(
        self, connection: sqlite3.Connection, owner: TaskOwner, timestamp: int, states: tuple[str, ...],
    ) -> sqlite3.Row:
        if not isinstance(owner, TaskOwner):
            raise DistributedError("task_owner_invalid", "Task owner is invalid.", 403)
        row = self._task(connection, owner.task_id)
        if (
            row["owner_id"] != owner.owner_id or row["owner_generation"] != owner.generation
            or row["owner_expires_at"] is None or row["owner_expires_at"] <= timestamp
        ):
            raise DistributedError("task_owner_stale", "Task ownership is stale or held by another worker.", 409)
        if row["state"] not in states:
            raise DistributedError("task_state_invalid", f"Task state {row['state']} does not permit this action.", 409)
        connection.execute(
            "UPDATE production_tasks SET owner_expires_at = ? WHERE task_id = ?",
            (timestamp + self.owner_ttl_seconds, owner.task_id),
        )
        return row

    def _transition(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        owner: TaskOwner | None,
        to_state: str,
        detail: dict[str, Any],
        timestamp: int,
        **fields: Any,
    ) -> None:
        if to_state not in _TRANSITIONS.get(row["state"], frozenset()):
            raise DistributedError("task_transition_invalid", f"Task cannot move from {row['state']} to {to_state}.", 409)
        version = row["state_version"] + 1
        assignments = ["state = ?", "state_version = ?", "updated_at = ?"]
        values: list[Any] = [to_state, version, timestamp]
        for key, value in fields.items():
            if key not in {
                "context_digest", "plan_json", "plan_id", "plan_digest", "route_json", "route_digest",
                "selected_model", "checkpoint_json", "result_json", "result_digest", "failure_code",
                "failure_message",
            }:
                raise ValueError("Unsupported task field")
            assignments.append(f"{key} = ?")
            values.append(value)
        cursor = connection.execute(
            f"UPDATE production_tasks SET {', '.join(assignments)} WHERE task_id = ? AND state_version = ?",
            (*values, row["task_id"], row["state_version"]),
        )
        if cursor.rowcount != 1:
            raise DistributedError("task_state_conflict", "Task state changed concurrently.", 409)
        self._event(
            connection, row["task_id"], version, row["state"], to_state,
            row["owner_generation"] if owner is None else owner.generation, detail, timestamp,
        )

    @staticmethod
    def _event(
        connection: sqlite3.Connection, task_id: str, version: int, from_state: str, to_state: str,
        generation: int, detail: dict[str, Any], timestamp: int, *, event_key: str | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO production_task_events(task_id, state_version, from_state, to_state, "
            "owner_generation, event_key, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id, version, from_state, to_state, generation, event_key or f"{task_id}:{version}",
                canonical_json(detail).decode("utf-8"), timestamp,
            ),
        )

    @staticmethod
    def _require_source(
        connection: sqlite3.Connection, project_id: str, device_id: str, binding_id: str, timestamp: int,
    ) -> None:
        binding = connection.execute(
            "SELECT state, expires_at FROM workspace_bindings WHERE binding_id = ? AND project_id = ? AND device_id = ?",
            (binding_id, project_id, device_id),
        ).fetchone()
        device = connection.execute("SELECT state FROM paired_devices WHERE device_id = ?", (device_id,)).fetchone()
        if binding is None or binding["state"] != "active" or (
            binding["expires_at"] is not None and binding["expires_at"] <= timestamp
        ):
            raise DistributedError("task_binding_revoked", "Workspace binding is revoked or expired.", 409)
        if device is None or device["state"] != "authorized":
            raise DistributedError("task_device_revoked", "Paired device is no longer authorized.", 409)

    def _require_live_source(
        self, connection: sqlite3.Connection, row: sqlite3.Row, timestamp: int, *, pre_admission: bool,
    ) -> None:
        if pre_admission and self._cancel_requested(connection, row["task_id"]):
            raise DistributedError("task_cancelled", "Task cancellation was requested.", 409)
        if row["revoked_at"] is not None:
            raise DistributedError("task_revoked", "Task authority was revoked.", 409)
        self._require_source(connection, row["project_id"], row["device_id"], row["binding_id"], timestamp)
        snapshot = connection.execute(
            "SELECT project_id, device_id, binding_id, manifest_digest, state, expires_at "
            "FROM immutable_snapshots WHERE snapshot_id = ?",
            (row["snapshot_id"],),
        ).fetchone()
        if (
            snapshot is None or snapshot["state"] != "available"
            or (snapshot["project_id"], snapshot["device_id"], snapshot["binding_id"])
            != (row["project_id"], row["device_id"], row["binding_id"])
            or not hmac.compare_digest(snapshot["manifest_digest"], row["manifest_digest"])
            or (pre_admission and (snapshot["expires_at"] is None or snapshot["expires_at"] <= timestamp))
        ):
            raise DistributedError("task_snapshot_unavailable", "Exact task snapshot is unavailable.", 410)

    def _require_policy_and_target(self, row: sqlite3.Row) -> None:
        if row["policy_version"] != POLICY_VERSION or not hmac.compare_digest(
            row["policy_fingerprint"], self.policy.fingerprint,
        ) or AutonomyMode.SUPERVISED not in self.policy.configuration.permitted_modes:
            raise DistributedError("task_policy_changed", "Trusted policy changed after task authorization.", 409)
        target = self.targets.get(row["target_id"])
        if target is None or target.image_digest != row["image_digest"] or (
            target.image_profile_id != row["image_profile_id"] or target.resource_profile_id != row["resource_profile"]
        ):
            raise DistributedError("task_target_changed", "Execution target changed after task authorization.", 409)

    @staticmethod
    def _require_plan_integrity(row: sqlite3.Row) -> None:
        if row["plan_json"] is None or row["route_json"] is None:
            raise DistributedError("task_plan_invalid", "Task has no validated plan.", 409)
        if not hmac.compare_digest(
            hashlib.sha256(row["plan_json"].encode("utf-8")).hexdigest(), row["plan_digest"] or "",
        ):
            raise DistributedError("task_plan_tampered", "Persisted plan does not match its digest.", 409)
        try:
            routed = route_digest(json.loads(row["route_json"]))
        except (ValueError, TypeError) as exc:
            raise DistributedError("task_route_changed", "Persisted route is invalid.", 409) from exc
        if not hmac.compare_digest(routed, row["route_digest"] or ""):
            raise DistributedError("task_route_changed", "Persisted route does not match its digest.", 409)

    def _authority_document(self, row: sqlite3.Row, scope_digest: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "task_id": row["task_id"], "project_id": row["project_id"],
            "device_id": row["device_id"], "binding_id": row["binding_id"],
            "snapshot_id": row["snapshot_id"], "manifest_digest": row["manifest_digest"],
            "principal_digest": row["principal_digest"], "goal_digest": row["goal_digest"],
            "autonomy_mode": row["autonomy_mode"], "policy_version": row["policy_version"],
            "policy_fingerprint": row["policy_fingerprint"],
            "context_digest": row["context_digest"],
            "plan_id": row["plan_id"],
            "plan_digest": hashlib.sha256((row["plan_json"] or "").encode("utf-8")).hexdigest(),
            "route_digest": row["route_digest"], "selected_model": row["selected_model"],
            "target_id": row["target_id"], "image_digest": row["image_digest"],
            "image_profile_id": row["image_profile_id"],
            "resource_profile": row["resource_profile"], "scope_digest": scope_digest,
        }

    def _live_authority(
        self, connection: sqlite3.Connection, row: sqlite3.Row, timestamp: int, *, pre_admission: bool,
    ) -> sqlite3.Row:
        """Recompute every covered binding and return the single live approval."""
        self._require_live_source(connection, row, timestamp, pre_admission=pre_admission)
        self._require_plan_integrity(row)
        self._require_policy_and_target(row)
        approvals = connection.execute(
            "SELECT * FROM production_task_approvals WHERE task_id = ? AND decision = 'approved'",
            (row["task_id"],),
        ).fetchall()
        if len(approvals) != 1:
            raise DistributedError("approval_missing", "Task has no single live plan approval.", 403)
        approval = approvals[0]
        if pre_admission:
            if approval["expires_at"] <= timestamp:
                raise DistributedError("approval_expired", "Plan approval expired.", 403)
        else:
            authorization = connection.execute(
                "SELECT expires_at, revoked_at, image_profile_id FROM broker_task_authorizations WHERE task_id = ? "
                "AND authorization_kind = ? AND approval_id = ?",
                (row["task_id"], PRODUCTION_AUTHORIZATION_KIND, approval["approval_id"]),
            ).fetchone()
            if authorization is None or authorization["revoked_at"] is not None:
                raise DistributedError("execution_authority_revoked", "Execution authority is not live.", 403)
            if authorization["expires_at"] <= timestamp:
                raise DistributedError("execution_authority_expired", "Execution authority expired.", 403)
        if not hmac.compare_digest(approval["plan_digest"], row["plan_digest"]):
            raise DistributedError("approval_superseded", "Plan changed after approval.", 403)
        authority = self._authority_document(row, approval["scope_digest"])
        if not hmac.compare_digest(digest_json(authority), approval["authority_digest"]):
            raise DistributedError("approval_authority_changed", "Covered task authority changed after approval.", 403)
        if not hmac.compare_digest(
            hashlib.sha256(approval["authority_json"].encode("utf-8")).hexdigest(), approval["authority_digest"],
        ):
            raise DistributedError("approval_authority_changed", "Stored task authority does not match approval.", 403)
        if not pre_admission and authorization["image_profile_id"] != authority["image_profile_id"]:
            raise DistributedError("approval_authority_changed", "Admitted image profile differs from approval.", 403)
        if not hmac.compare_digest(
            hashlib.sha256(approval["scope_json"].encode("utf-8")).hexdigest(), approval["scope_digest"],
        ):
            raise DistributedError("approval_scope_tampered", "Approval scope does not match its digest.", 403)
        return approval

    @staticmethod
    def _close_broker_authority(connection: sqlite3.Connection, task_id: str, timestamp: int) -> None:
        connection.execute(
            "UPDATE broker_task_authorizations SET revoked_at = ? WHERE task_id = ? AND revoked_at IS NULL",
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE broker_task_leases SET revoked_at = ? WHERE task_id = ? AND revoked_at IS NULL",
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE broker_snapshot_grants SET revoked_at = ? WHERE task_id = ? AND revoked_at IS NULL",
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE broker_claims SET state = 'revoked', revoked_at = ? WHERE task_id = ? AND state = 'issued'",
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE broker_operation_provenance SET state = 'revoked', updated_at = ? "
            "WHERE task_id = ? AND state = 'issued'",
            (timestamp, task_id),
        )

    @staticmethod
    def _release_contract(connection: sqlite3.Connection, task_id: str, state: str, timestamp: int) -> None:
        connection.execute(
            "UPDATE distributed_tasks SET state = ?, updated_at = ? WHERE task_id = ? "
            "AND state IN ('not_enabled', 'queued', 'claimed')",
            (state, timestamp, task_id),
        )

    @staticmethod
    def _release_slot(connection: sqlite3.Connection, task_id: str) -> None:
        connection.execute("DELETE FROM production_execution_slot WHERE slot = 1 AND task_id = ?", (task_id,))


class _Transaction:
    def __init__(self, database: MetadataDatabase) -> None:
        self._context = database.connect()
        self._connection: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        self._connection = self._context.__enter__()
        self._connection.execute("BEGIN IMMEDIATE")
        return self._connection

    def __exit__(self, exc_type, exc, traceback) -> bool:
        assert self._connection is not None
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
        finally:
            self._context.__exit__(exc_type, exc, traceback)
        return False


_RECONCILABLE_KINDS = frozenset({"prepare", "start", "status", "complete", "cancel", "terminate", "remove"})
_EMPTY_ARGUMENTS_DIGEST = hashlib.sha256(canonical_json({})).hexdigest()


def _reconcilable_result(evidence: sqlite3.Row | None, kind: str) -> dict[str, Any] | None:
    """Re-run the adapter's claim-bound result validation on a durable Core record."""
    from synai.broker.protocol import TaskClaim
    from synai.web.broker_adapter import _validate_result_schema

    if evidence is None:
        return None
    try:
        if not hmac.compare_digest(
            hashlib.sha256(evidence["result_json"].encode("utf-8")).hexdigest(), evidence["result_digest"],
        ):
            return None
        claim = TaskClaim.from_dict(json.loads(evidence["claim_json"]))
        if not hmac.compare_digest(
            hashlib.sha256(canonical_json(claim.to_dict())).hexdigest(), evidence["claim_digest"],
        ) or claim.tool_kind != kind:
            return None
        result = json.loads(evidence["result_json"]).get("result")
        if not isinstance(result, dict):
            return None
        _validate_result_schema(claim, kind, {}, result)
    except (KeyError, TypeError, ValueError, BrokerError):
        return None
    return result


def _now(now: int | None) -> int:
    return int(time.time()) if now is None else now


def _bounded_json(value: object, maximum: int, label: str) -> str:
    serialized = canonical_json(value)
    if len(serialized) > maximum:
        raise DistributedError("task_record_too_large", f"Task {label} exceeds its persisted bound.", 413)
    return serialized.decode("utf-8")

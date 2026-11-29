"""Bounded browser projections of the existing production task ledger."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import time
from typing import Any

from synai.coding_agent.state import AgentPlan
from synai.web.database import MetadataDatabase
from synai.web.distributed import DistributedError
from synai.web.task_authority import (
    MAX_CHECKPOINT_BYTES,
    MAX_CREATION_GENERATION,
    MAX_PLAN_BYTES,
    MAX_RESULT_BYTES,
    MAX_ROUTE_BYTES,
    ProductionTaskAuthority,
    _pending_legacy_task,
    digest_json,
    principal_digest,
)


def _invalid() -> DistributedError:
    return DistributedError("task_record_invalid", "Production task record failed integrity checks.", 409)


def _document(value: str | None, limit: int) -> dict[str, Any]:
    # Earlier records used character limits; four UTF-8 bytes per character is the maximum.
    if not isinstance(value, str) or len(value) > limit or len(value.encode("utf-8")) > 4 * limit:
        raise _invalid()
    try:
        result = json.loads(value)
    except (ValueError, RecursionError) as exc:
        raise _invalid() from exc
    if not isinstance(result, dict):
        raise _invalid()
    return result


def _owned_task(
    connection: sqlite3.Connection, project_id: str, task_id: str, principal_token_hash: str,
) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM production_tasks WHERE task_id = ? AND project_id = ? AND principal_digest = ?",
        (task_id, project_id, principal_digest(principal_token_hash)),
    ).fetchone()
    if row is None:
        raise DistributedError("task_not_found", "Production task was not found.", 404)
    return row


def _creation_session(connection: sqlite3.Connection, token_hash: str, now: int) -> sqlite3.Row:
    row = connection.execute(
        "SELECT task_creation_generation, task_creation_pending FROM sessions "
        "WHERE token_hash = ? AND expires_at > ?", (token_hash, now),
    ).fetchone()
    if row is None:
        raise DistributedError("unauthenticated", "Authentication required.", 401)
    if type(row["task_creation_generation"]) is not int or not (
        0 <= row["task_creation_generation"] <= MAX_CREATION_GENERATION
    ):
        raise DistributedError("task_creation_record_invalid", "Task creation recovery state is invalid.", 409)
    return row


def _creation_task(
    connection: sqlite3.Connection, task_id: str, token_hash: str,
) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM production_tasks WHERE task_id = ? AND principal_digest = ?",
        (task_id, principal_digest(token_hash)),
    ).fetchone()
    if row is None:
        raise DistributedError("task_not_found", "Production task was not found.", 404)
    if (
        not isinstance(row["goal"], str) or not row["goal"].strip() or len(row["goal"]) > 16_384
        or any(not isinstance(row[name], str) or not re.fullmatch(r"[a-f0-9]{32}", row[name])
               for name in ("task_id", "project_id", "snapshot_id", "target_id"))
        or not isinstance(row["creation_key"], str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", row["creation_key"])
        or not isinstance(row["goal_digest"], str) or not isinstance(row["request_digest"], str)
        or row["autonomy_mode"] != "supervised"
    ):
        raise DistributedError("task_creation_record_invalid", "Task creation recovery state is invalid.", 409)
    request_digest = digest_json({
        "principal": row["principal_digest"], "project_id": row["project_id"],
        "snapshot_id": row["snapshot_id"], "goal": row["goal"],
        "mode": row["autonomy_mode"], "target_id": row["target_id"],
    })
    if (
        not hmac.compare_digest(hashlib.sha256(row["goal"].encode("utf-8")).hexdigest(), row["goal_digest"])
        or not hmac.compare_digest(request_digest, row["request_digest"])
    ):
        raise DistributedError("task_creation_record_invalid", "Task creation recovery state is invalid.", 409)
    return row


def task_creation_state(database: MetadataDatabase, token_hash: str) -> dict[str, Any]:
    with database.connect() as connection:
        connection.execute("BEGIN")
        session = _creation_session(connection, token_hash, int(time.time()))
        pending = None
        legacy = None if session["task_creation_pending"] is not None else _pending_legacy_task(
            connection, principal_digest(token_hash),
        )
        task_id = session["task_creation_pending"] if legacy is None else legacy["task_id"]
        if task_id is not None:
            row = _creation_task(connection, task_id, token_hash)
            if row["creation_acknowledged_at"] is not None or (
                legacy is None and (row["creation_legacy"] != 0
                                    or row["creation_generation"] != session["task_creation_generation"])
            ) or (legacy is not None and (row["creation_legacy"] != 1 or row["creation_generation"] is not None)):
                raise DistributedError("task_creation_record_invalid", "Task creation recovery state is invalid.", 409)
            pending = {key: row[key] for key in (
                "task_id", "project_id", "snapshot_id", "target_id", "goal",
            )}
            pending["idempotency_key"] = row["creation_key"]
        return {"generation": session["task_creation_generation"], "pending": pending}


def acknowledge_task_creation(
    database: MetadataDatabase, token_hash: str, task_id: str, generation: int,
) -> dict[str, Any]:
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            now = int(time.time())
            session = _creation_session(connection, token_hash, now)
            row = _creation_task(connection, task_id, token_hash)
            exhausted = generation == MAX_CREATION_GENERATION
            legacy_pending = row["creation_legacy"] == 1 and row["creation_acknowledged_at"] is None
            exhausted_legacy_replay = (
                exhausted and row["creation_legacy"] == 1 and row["creation_acknowledged_at"] is not None
                and row["creation_generation"] is None
            )
            if legacy_pending:
                first = _pending_legacy_task(connection, principal_digest(token_hash))
                if (
                    row["creation_generation"] is not None or session["task_creation_pending"] is not None
                    or session["task_creation_generation"] != generation or first is None
                    or first["task_id"] != task_id
                ):
                    raise DistributedError("task_creation_stale", "Task creation generation changed. Refresh recovery.", 409)
            elif not exhausted_legacy_replay and row["creation_generation"] != generation:
                raise DistributedError("task_creation_stale", "Task creation generation changed. Refresh recovery.", 409)
            if row["creation_acknowledged_at"] is not None:
                if session["task_creation_generation"] < generation or (
                    session["task_creation_generation"] == generation and not exhausted
                ):
                    raise DistributedError("task_creation_record_invalid", "Task creation recovery state is invalid.", 409)
            else:
                if session["task_creation_generation"] != generation or (
                    not legacy_pending and session["task_creation_pending"] != task_id
                ):
                    raise DistributedError("task_creation_stale", "Task creation generation changed. Refresh recovery.", 409)
                connection.execute(
                    "UPDATE production_tasks SET creation_acknowledged_at = ?, creation_generation = ? "
                    "WHERE task_id = ?",
                    (now, None if legacy_pending and exhausted else generation, task_id),
                )
                connection.execute(
                    "UPDATE sessions SET task_creation_pending = NULL, task_creation_generation = ? "
                    "WHERE token_hash = ?",
                    (generation if exhausted else generation + 1, token_hash),
                )
            result = {
                "acknowledged": True,
                "generation": max(session["task_creation_generation"], generation if exhausted else generation + 1),
            }
            connection.commit()
            return result
        except BaseException:
            connection.rollback()
            raise


def _digest_matches(value: str | None, expected: str | None) -> bool:
    return isinstance(value, str) and isinstance(expected, str) and hmac.compare_digest(
        hashlib.sha256(value.encode("utf-8")).hexdigest(), expected,
    )


def task_detail(
    database: MetadataDatabase, project_id: str, task_id: str, principal_token_hash: str,
) -> dict[str, Any]:
    with database.connect() as connection:
        connection.execute("BEGIN")
        row = _owned_task(connection, project_id, task_id, principal_token_hash)
        approval = connection.execute(
            "SELECT * FROM production_task_approvals WHERE task_id = ? "
            "ORDER BY requested_at DESC, rowid DESC LIMIT 1", (task_id,),
        ).fetchone()
        commands = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM production_task_events WHERE event_key = ?) "
            "AS preparation_requested, "
            "EXISTS(SELECT 1 FROM production_task_events WHERE event_key = ?) "
            "AS execution_reserved, "
            "EXISTS(SELECT 1 FROM production_task_events WHERE event_key = ?) "
            "AS execution_requested",
            (f"task-command:{task_id}:prepare", f"task-command:{task_id}:reserve_execution",
             f"task-command:{task_id}:execute"),
        ).fetchone()
        cancellation_requested = ProductionTaskAuthority._cancel_requested(connection, task_id)
        execution_reservation_invalid = False
        if row["state"] == "approved" and (commands["execution_reserved"] or commands["execution_requested"]):
            try:
                reservation = ProductionTaskAuthority._execution_reservation(
                    connection, task_id, latest_version=row["state_version"],
                )
                if approval is None or approval["decision"] != "approved":
                    raise _invalid()
                command = ProductionTaskAuthority._command_record(connection, task_id, "execute")
                if (commands["execution_requested"] and command is None) or (
                    command is not None and command["state_version"] > row["state_version"]
                ):
                    raise _invalid()
                key_digest = reservation["key_digest"] if command is None else (
                    ProductionTaskAuthority._command_details(command["detail_json"], "execute")["key_digest"]
                )
                ProductionTaskAuthority._require_execution_reservation(
                    connection, task_id, approval, key_digest,
                    before_version=None if command is None else command["state_version"],
                )
            except DistributedError:
                execution_reservation_invalid = True

    plan = None
    routes: dict[str, str] = {}
    if row["plan_json"] is not None:
        plan = _document(row["plan_json"], MAX_PLAN_BYTES)
        route = _document(row["route_json"], MAX_ROUTE_BYTES)
        try:
            ProductionTaskAuthority._require_plan_integrity(row)
            AgentPlan.from_dict(plan)
        except (DistributedError, ValueError, TypeError) as exc:
            raise _invalid() from exc
        for role, decision in route.items():
            if not isinstance(role, str) or not isinstance(decision, dict) or not isinstance(decision.get("selected_model"), str):
                raise _invalid()
            routes[role] = decision["selected_model"]

    approval_view = None
    if approval is not None:
        scope = _document(approval["scope_json"], MAX_PLAN_BYTES)
        authority = _document(approval["authority_json"], MAX_ROUTE_BYTES)
        if (
            plan is None or approval["plan_digest"] != row["plan_digest"]
            or not _digest_matches(approval["scope_json"], approval["scope_digest"])
            or not _digest_matches(approval["authority_json"], approval["authority_digest"])
            or any(authority.get(key) != row[key] for key in (
                "task_id", "project_id", "device_id", "binding_id", "snapshot_id", "manifest_digest",
                "principal_digest", "goal_digest", "autonomy_mode", "policy_version", "policy_fingerprint",
                "context_digest", "plan_id", "plan_digest", "route_digest", "selected_model",
                "target_id", "image_digest", "resource_profile",
            ))
            or (row["image_profile_id"] is not None and authority.get("image_profile_id") != row["image_profile_id"])
            or authority.get("scope_digest") != approval["scope_digest"]
        ):
            raise _invalid()
        approval_view = {
            "approval_id": approval["approval_id"], "decision": approval["decision"],
            "plan_digest": approval["plan_digest"], "scope": scope,
            "scope_digest": approval["scope_digest"], "authority_digest": approval["authority_digest"],
            "expires_at": approval["expires_at"], "image_profile_id": authority.get("image_profile_id"),
        }

    checkpoint = {} if row["checkpoint_json"] is None else _document(row["checkpoint_json"], MAX_CHECKPOINT_BYTES)
    result = None
    if row["state"] == "completed":
        result = _document(row["result_json"], MAX_RESULT_BYTES)
        if (
            not _digest_matches(row["result_json"], row["result_digest"])
            or result.get("task_id") != task_id or result.get("project_id") != project_id
            or result.get("snapshot_id") != row["snapshot_id"]
            or result.get("client_workspace_modified") is not False
            or not isinstance(result.get("diff"), str) or len(result["diff"]) > 64 * 1024
        ):
            raise _invalid()
        if "diff_incomplete" not in result:
            result["diff_incomplete"] = None
    return {
        "task_id": task_id, "project_id": project_id, "snapshot_id": row["snapshot_id"],
        "device_id": row["device_id"], "binding_id": row["binding_id"],
        "manifest_digest": row["manifest_digest"], "goal": row["goal"],
        "state": row["state"], "state_version": row["state_version"],
        "failure_code": row["failure_code"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        "target_id": row["target_id"], "image_digest": row["image_digest"], "image_profile_id": row["image_profile_id"],
        "resource_profile": row["resource_profile"], "cancellation_requested": cancellation_requested,
        "preparation_requested": bool(commands["preparation_requested"]),
        "execution_reserved": bool(commands["execution_reserved"]),
        "execution_requested": bool(commands["execution_requested"]),
        "execution_reservation_invalid": execution_reservation_invalid,
        "plan": plan, "route_models": routes,
        "approval": approval_view,
        "progress": {
            "completed_steps": checkpoint.get("completed_steps", []),
            "repair_attempts": checkpoint.get("repairs", 0),
            "verification_history": checkpoint.get("verification_history", []),
            "review": checkpoint.get("review"),
        },
        "result": result,
    }


def task_events(
    database: MetadataDatabase, project_id: str, task_id: str, principal_token_hash: str,
    *, after_version: int, limit: int,
) -> dict[str, Any]:
    with database.connect() as connection:
        connection.execute("BEGIN")
        row = _owned_task(connection, project_id, task_id, principal_token_hash)
        rows = connection.execute(
            "SELECT state_version, from_state, to_state, detail_json, created_at "
            "FROM production_task_events WHERE task_id = ? AND state_version > ? "
            "ORDER BY state_version LIMIT ?",
            (task_id, after_version, limit + 1),
        ).fetchall()
    events = []
    for event in rows[:limit]:
        detail = _document(event["detail_json"], MAX_CHECKPOINT_BYTES)
        attempt = detail.get("attempt")
        events.append({
            "state_version": event["state_version"], "from_state": event["from_state"],
            "to_state": event["to_state"], "created_at": event["created_at"],
            "repair_attempt": attempt if type(attempt) is int and 1 <= attempt <= 2 else None,
        })
    return {
        "task_id": task_id, "project_id": project_id, "state_version": row["state_version"],
        "events": events, "has_more": len(rows) > limit,
    }

"""Phase 13F-D operator reconciliation of ``uncertain`` production tasks.

An uncertain task keeps the global execution slot until the Broker, reached over the
existing mutual-TLS transport, returns exact-allocation evidence that Core can bind to its
own signed request and durable records. Core never fabricates evidence: it only signs a
request, verifies what the authenticated Broker peer returned and, on an explicit
operator decision, settles the task as ``failed`` without replaying any work.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from synai.broker.protocol import BrokerError, canonical_json
from synai.broker.reconciliation import (
    MAX_CLOCK_SKEW_SECONDS,
    MAX_EVIDENCE_AGE_SECONDS,
    MAX_EVIDENCE_BYTES,
    ReconciliationRequest,
    proves_release,
    reconciliation_fence,
    validate_evidence_shape,
)
from synai.web.broker_adapter import (
    BrokerTransportInterrupted,
    DisabledBrokerTransport,
    BrokerTransportRejected,
    BrokerTransportUnavailable,
)
from synai.web.broker_authority import CoreBrokerAuthority
from synai.web.broker_transport import MutualTLSBrokerTransport
from synai.web.distributed import DistributedError
from synai.web.task_authority import MAX_OPERATIONS_PER_TASK, ProductionTaskAuthority, principal_digest

REQUEST_LIFETIME_SECONDS = 60
# Releasable evidence must be acted on promptly; afterwards a fresh Broker observation is required.
DECISION_WINDOW_SECONDS = 900
MAX_AUDIT_ROWS = 50
MAX_AUDIT_DETAIL_BYTES = 4096
MAX_HISTORY_ROWS = 50
HISTORY_BATCH_ROWS = 32
# Legacy task JSON limits counted Unicode characters, so a valid task row can
# contain about 11.4 MiB of UTF-8 across result, checkpoint, plan, route, model,
# goal and error fields. Leave room for bounded scalar fields and SQLite framing.
HISTORY_SQLITE_LENGTH_LIMIT = 16 * 1024 * 1024
MAX_HISTORY_SCANS = 8
HISTORY_SCAN_IDLE_SECONDS = 300
_HISTORY_PENDING = "reconciliation_history_validation_pending"
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_ID = re.compile(r"[a-f0-9]{32}\Z")
_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_UNRESOLVED_OPERATION_STATES = ("intent", "claimed", "dispatched", "uncertain")
_EVIDENCE_COLUMNS = (
    "e.evidence_id, e.request_id, e.task_id, substr(e.evidence_json, 1, ?) AS evidence_json, "
    "e.evidence_digest, e.peer_identity, substr(e.observed_state, 1, 65) AS observed_state, "
    "e.releasable, substr(e.refusal_code, 1, 65) AS refusal_code, e.received_at"
)


@contextlib.contextmanager
def _bounded_history_reads(connection: sqlite3.Connection):
    previous = connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, min(previous, HISTORY_SQLITE_LENGTH_LIMIT))
    try:
        yield
    except sqlite3.DataError as exc:
        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
            raise
        raise DistributedError(
            "reconciliation_history_invalid", "Reconciliation history failed integrity checks.", 409,
        ) from exc
    finally:
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, previous)


class ReconciliationTransport(Protocol):
    async def reconcile(self, request: dict[str, Any], signature: str) -> tuple[dict[str, Any], str]: ...


@dataclass
class _HistoryScan:
    manager: contextlib.AbstractContextManager[sqlite3.Connection]
    connection: sqlite3.Connection
    version: int
    cursor: int | None = None
    request_cursor: int = 0
    stage: str = "evidence"
    last_used: float = 0.0


class TaskReconciliationService:
    """Read-only inspection, Broker evidence requests and idempotent operator decisions."""

    def __init__(
        self,
        tasks: ProductionTaskAuthority,
        authority: CoreBrokerAuthority,
        transport: ReconciliationTransport,
        *,
        broker_identity: str | None,
        allow_removal: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if authority.production_authority is not tasks:
            raise ValueError("Broker authority must be bound to the production task authority")
        if broker_identity is None:
            # No pinned Broker: read-only inspection only; no evidence can verify or release.
            if not isinstance(transport, DisabledBrokerTransport) or allow_removal:
                raise ValueError("A Broker transport requires the pinned Broker identity")
        elif not isinstance(broker_identity, str) or not _HASH.fullmatch(broker_identity):
            raise ValueError("Configured Broker identity must be a SHA-256 certificate fingerprint")
        self.tasks = tasks
        self.authority = authority
        self.transport = transport
        self.broker_identity = broker_identity
        # ``remove`` asks the Broker for host side effects; it is a separate deployment authorization.
        self.allow_removal = allow_removal is True
        self.database = tasks.database
        self._clock = clock
        self._history_lock = threading.Lock()
        self._history_scans: dict[tuple[str, str, str, str, str], _HistoryScan] = {}

    def close(self) -> None:
        with self._history_lock:
            for scan in self._history_scans.values():
                scan.manager.__exit__(None, None, None)
            self._history_scans.clear()

    # -- read-only inspection -------------------------------------------------------------

    def inspect(self, task_id: str, *, project_id: str, principal_token_hash: str) -> dict[str, Any]:
        broker_evidence = self.broker_identity is not None and not isinstance(
            self.transport, (DisabledBrokerTransport, MutualTLSBrokerTransport),
        )
        with self.database.connect() as connection, _bounded_history_reads(connection):
            connection.execute("BEGIN")
            row = self._operator_task(connection, task_id, project_id, principal_digest(principal_token_hash))
            now = self._now()
            authorization = connection.execute(
                "SELECT allocation_id, snapshot_digest, image_digest, "
                "substr(resource_profile_id, 1, 33) AS resource_profile_id, revoked_at "
                "FROM broker_task_authorizations WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if authorization is not None and len(authorization["resource_profile_id"]) > 32:
                raise DistributedError(
                    "reconciliation_history_invalid", "Reconciliation authorization exceeds its bound.", 409,
                )
            operations = [dict(item) for item in connection.execute(
                "SELECT operation_id, sequence, substr(kind, 1, 1025) AS kind, state, "
                "substr(claim_id, 1, 33) AS claim_id, "
                "substr(error_code, 1, 1025) AS error_code FROM production_task_operations "
                "WHERE task_id = ? ORDER BY sequence LIMIT ?",
                (task_id, MAX_OPERATIONS_PER_TASK + 1),
            )]
            claim_rows = connection.execute(
                "SELECT substr(claim_id, 1, 33) AS claim_id, substr(operation_id, 1, 33) AS operation_id, "
                "generation, state, issued_at, rowid FROM broker_claims "
                "WHERE task_id = ? LIMIT ?",
                (task_id, MAX_OPERATIONS_PER_TASK + 1),
            ).fetchall()
            if len(operations) > MAX_OPERATIONS_PER_TASK or len(claim_rows) > MAX_OPERATIONS_PER_TASK or any(
                len(item["kind"]) > 1024
                or (item["error_code"] is not None and len(item["error_code"]) > 1024)
                or (item["claim_id"] is not None and (
                    not isinstance(item["claim_id"], str) or not _ID.fullmatch(item["claim_id"])
                ))
                for item in operations
            ) or any(
                not isinstance(item["claim_id"], str) or not _ID.fullmatch(item["claim_id"])
                or not isinstance(item["operation_id"], str) or not _ID.fullmatch(item["operation_id"])
                for item in claim_rows
            ):
                raise DistributedError(
                    "reconciliation_history_invalid", "Reconciliation operation history exceeds its bound.", 409,
                )
            claims = [
                {key: item[key] for key in ("claim_id", "operation_id", "generation", "state")}
                for item in sorted(claim_rows, key=lambda value: (value["issued_at"], value["rowid"]))
            ]
            request_rows = connection.execute(
                "SELECT request_id, mode, lease_generation, state, substr(error_code, 1, 1025) AS error_code, "
                "requested_by, created_at, updated_at "
                "FROM production_reconciliation_requests WHERE task_id = ? ORDER BY lease_generation DESC LIMIT ?",
                (task_id, MAX_HISTORY_ROWS + 1),
            ).fetchall()
            if any(item["error_code"] is not None and len(item["error_code"]) > 1024 for item in request_rows):
                raise DistributedError(
                    "reconciliation_history_invalid", "Reconciliation request history exceeds its bound.", 409,
                )
            requests = [dict(item) for item in reversed(request_rows[:MAX_HISTORY_ROWS])]
            requests_truncated = len(request_rows) > MAX_HISTORY_ROWS
            earliest_generation = requests[0]["lease_generation"] if requests else 0
            evidence_page = connection.execute(
                f"SELECT {_EVIDENCE_COLUMNS}, r.lease_generation, r.mode, r.allocation_id, "
                "substr(r.request_json, 1, ?) AS request_json, r.request_digest, r.state AS request_state "
                "FROM production_reconciliation_evidence e "
                "JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
                "WHERE r.task_id = ? AND r.lease_generation >= ? AND e.task_id = r.task_id "
                "ORDER BY r.lease_generation DESC LIMIT ?",
                (MAX_EVIDENCE_BYTES + 1, MAX_EVIDENCE_BYTES + 1, task_id, earliest_generation, MAX_HISTORY_ROWS),
            ).fetchall()
            evidence_rows = list(reversed(evidence_page))
            refusals: dict[str, str] = {}
            for item in evidence_rows:
                refusal = None
                if item["releasable"]:
                    if not requests or item["request_id"] != requests[-1]["request_id"]:
                        refusal = "reconciliation_evidence_superseded"
                    elif requests_truncated:
                        refusal = "reconciliation_history_exceeds_inspection_limit"
                    elif self.broker_identity is None:
                        refusal = "broker_identity_unpinned"
                    elif not hmac.compare_digest(item["peer_identity"], self.broker_identity):
                        refusal = "broker_identity_mismatch"
                    else:
                        refusal = self._release_refusal(connection, row, item, self._now())
                        if refusal is None and not 0 <= self._now() - item["received_at"] <= DECISION_WINDOW_SECONDS:
                            refusal = "reconciliation_evidence_expired"
                if refusal is not None:
                    refusals[item["evidence_id"]] = refusal
            decision_rows = connection.execute(
                "SELECT evidence_id, decision, decided_by, decided_at FROM production_reconciliation_decisions "
                "WHERE task_id = ? ORDER BY decided_at DESC, rowid DESC LIMIT ?",
                (task_id, MAX_HISTORY_ROWS + 1),
            ).fetchall()
            audit_rows = connection.execute(
                "SELECT audit_id, actor, substr(action, 1, 1025) AS action, "
                "substr(detail_json, 1, ?) AS detail_json, created_at FROM production_reconciliation_audit "
                "WHERE task_id = ? ORDER BY audit_id DESC LIMIT ?",
                (MAX_AUDIT_DETAIL_BYTES + 1, task_id, MAX_AUDIT_ROWS),
            ).fetchall()
            slot = connection.execute(
                "SELECT task_id FROM production_execution_slot WHERE slot = 1",
            ).fetchone()
        evidence = []
        for item in evidence_rows:
            summary = self._evidence_summary(item)
            if item["evidence_id"] in refusals:
                summary["releasable"] = False
                summary["refusal_code"] = refusals[item["evidence_id"]]
            evidence.append(summary)
        decisions = [dict(item) for item in reversed(decision_rows[:MAX_HISTORY_ROWS])]
        audit = []
        for item in audit_rows:
            try:
                raw = item["detail_json"]
                if len(item["action"]) > 1024 or len(raw.encode("utf-8")) > MAX_AUDIT_DETAIL_BYTES:
                    raise ValueError("Audit record exceeds its bound")
                detail = json.loads(raw)
                if not isinstance(detail, dict) or canonical_json(detail).decode("utf-8") != raw:
                    raise ValueError("Audit record is not canonical")
            except (ValueError, TypeError, RecursionError, UnicodeError) as exc:
                raise DistributedError(
                    "reconciliation_history_invalid", "Reconciliation audit history is invalid.", 409,
                ) from exc
            audit.append({key: item[key] for key in ("audit_id", "actor", "action", "created_at")} | {
                "detail": detail,
            })
        now = self._now()
        for item in evidence:
            if item["releasable"] and not 0 <= now - item["received_at"] <= DECISION_WINDOW_SECONDS:
                item["releasable"] = False
                item["refusal_code"] = "reconciliation_evidence_expired"
        latest = requests[-1] if requests else None
        live_owner = row["owner_expires_at"] is not None and row["owner_expires_at"] > now
        unresolved = [item for item in operations if item["state"] in _UNRESOLVED_OPERATION_STATES]
        releasable = None
        remaining: list[str] = []
        if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
            remaining.append("worker_cleanup_unresolved")
        if row["state"] == "uncertain":
            if slot is not None and slot["task_id"] == task_id:
                remaining.append("execution_slot_held")
            if live_owner:
                remaining.append("task_owner_live")
            if unresolved:
                remaining.append("operations_unresolved")
            if latest is not None and latest["state"] == "sent":
                remaining.append("reconciliation_request_unanswered")
            candidate = next(
                (item for item in evidence if latest is not None and item["request_id"] == latest["request_id"]),
                None,
            )
            if candidate is None:
                remaining.append("allocation_removal_unproven")
            elif not candidate["releasable"]:
                reason = candidate["refusal_code"] or "allocation_removal_unproven"
                if reason not in remaining:
                    remaining.append(reason)
            elif now - candidate["received_at"] > DECISION_WINDOW_SECONDS:
                remaining.append("reconciliation_evidence_expired")
            elif self.broker_identity is None:
                # Mirrors ``decide``: evidence is usable only from the currently pinned Broker.
                remaining.append("broker_identity_unpinned")
            elif not hmac.compare_digest(candidate["peer_identity"], self.broker_identity):
                remaining.append("broker_identity_mismatch")
            else:
                releasable = candidate["evidence_id"]
        return {
            "task_id": task_id,
            "state": row["state"],
            "failure_code": row["failure_code"],
            "failure_message": row["failure_message"],
            "holds_execution_slot": slot is not None and slot["task_id"] == task_id,
            "live_owner": live_owner,
            "authorization": None if authorization is None else {
                "allocation_id": authorization["allocation_id"],
                "snapshot_digest": authorization["snapshot_digest"],
                "image_digest": authorization["image_digest"],
                "resource_profile": authorization["resource_profile_id"],
                "revoked": authorization["revoked_at"] is not None,
            },
            "unresolved_operations": unresolved,
            "claims": claims,
            "requests": requests,
            "evidence": evidence,
            "decisions": decisions,
            "history_truncated": {
                "requests": requests_truncated,
                "evidence": requests_truncated,
                "decisions": len(decision_rows) > MAX_HISTORY_ROWS,
            },
            "audit": audit,
            "remaining_uncertainty": remaining,
            "releasable_evidence_id": releasable,
            "capabilities": {
                "broker_evidence": broker_evidence,
                "allocation_removal": broker_evidence and self.allow_removal,
            },
        }

    # -- Broker evidence ------------------------------------------------------------------

    async def request_evidence(
        self, task_id: str, *, project_id: str, mode: str, principal_token_hash: str, confirm_task_id: str,
    ) -> dict[str, Any]:
        operator = principal_digest(principal_token_hash)
        with self.database.connect() as connection, _bounded_history_reads(connection):
            self._operator_task(connection, task_id, project_id, operator)
        if mode not in {"inspect", "remove"}:
            raise DistributedError("reconciliation_mode_invalid", "Reconciliation mode is invalid.", 422)
        self._confirm(task_id, confirm_task_id)
        if self.broker_identity is None or isinstance(self.transport, DisabledBrokerTransport):
            # Refused before the write-ahead: no generation is consumed and nothing reaches a Broker.
            raise DistributedError(
                "production_broker_not_qualified",
                "Fresh Broker evidence is unavailable until the production Broker is qualified.", 503,
            )
        if isinstance(self.transport, MutualTLSBrokerTransport):
            raise DistributedError(
                "broker_peer_pinning_unavailable",
                "Broker reconciliation cannot dispatch without a verified stream-bound leaf pin.", 503,
            )
        if mode == "remove" and not self.allow_removal:
            raise DistributedError(
                "reconciliation_removal_not_authorized",
                "Broker allocation removal is not authorized for this deployment.", 403,
            )
        request, signature = self._write_ahead(task_id, project_id, mode, operator)
        try:
            async with asyncio.timeout(max(1, request.deadline - self._now())):
                reply, peer = await self.transport.reconcile(request.to_dict(), signature)
        except asyncio.CancelledError:
            self._fail_request(request, operator, "reconciliation_cancelled")
            raise
        except BrokerTransportRejected as exc:
            return self._fail_request(request, operator, _code(exc.code, "broker_rejected"))
        except (BrokerTransportUnavailable, BrokerTransportInterrupted) as exc:
            reason = getattr(exc, "code", None) or (str(exc.args[0]) if exc.args else "")
            return self._fail_request(request, operator, _code(reason, "broker_unreachable"))
        except TimeoutError:
            return self._fail_request(request, operator, "broker_reconciliation_timeout")
        except Exception:
            return self._fail_request(request, operator, "broker_reconciliation_failed")
        return self._record_evidence(request, operator, reply, peer)

    def _write_ahead(
        self, task_id: str, project_id: str, mode: str, operator: str,
    ) -> tuple[ReconciliationRequest, str]:
        with self.tasks.transaction() as connection, _bounded_history_reads(connection):
            now = self._now()
            row = self._operator_task(connection, task_id, project_id, operator)
            if row["state"] != "uncertain":
                raise DistributedError("task_not_uncertain", "Only an uncertain task can be reconciled.", 409)
            if row["owner_expires_at"] is not None and row["owner_expires_at"] > now:
                raise DistributedError("task_owner_conflict", "Task still has a live owner.", 409)
            authorization = self._authorization(connection, row)
            if connection.execute(
                "SELECT 1 FROM broker_claims WHERE task_id = ? AND state = 'issued' AND revoked_at IS NULL LIMIT 1",
                (task_id,),
            ).fetchone() is not None:
                raise DistributedError("operation_active", "A Broker claim is still issuable.", 409)
            pending = connection.execute(
                "SELECT request_id, task_id, allocation_id, mode, lease_generation, "
                "substr(request_json, 1, ?) AS request_json, request_digest "
                "FROM production_reconciliation_requests WHERE task_id = ? AND state = 'sent' "
                "ORDER BY lease_generation DESC LIMIT 1",
                (MAX_EVIDENCE_BYTES + 1, task_id),
            ).fetchone()
            if pending is not None:
                try:
                    pending_request = self._history_request(pending)
                    if any(getattr(pending_request, name) != authorization[name] for name in (
                        "allocation_id", "snapshot_digest", "image_digest",
                    )) or (
                        pending_request.resource_profile != authorization["resource_profile_id"]
                    ):
                        raise ValueError("Pending request is not bound to task authority")
                except (BrokerError, ValueError, TypeError, RecursionError, UnicodeError) as exc:
                    raise DistributedError(
                        "reconciliation_history_invalid", "Pending reconciliation request is invalid.", 409,
                    ) from exc
                if pending_request.deadline > now:
                    raise DistributedError(
                        "reconciliation_in_progress", "A reconciliation request is still outstanding.", 409,
                    )
            lease = connection.execute(
                "SELECT generation FROM broker_task_leases WHERE task_id = ?", (task_id,),
            ).fetchone()
            previous = connection.execute(
                "SELECT max(lease_generation) AS generation FROM production_reconciliation_requests WHERE task_id = ?",
                (task_id,),
            ).fetchone()["generation"]
            generation = max(1, 0 if lease is None else lease["generation"], previous or 0) + 1
            request = ReconciliationRequest(
                schema_version=1, request_id=secrets.token_hex(16), task_id=task_id,
                allocation_id=authorization["allocation_id"], mode=mode, lease_generation=generation,
                snapshot_digest=authorization["snapshot_digest"], image_digest=authorization["image_digest"],
                resource_profile=authorization["resource_profile_id"],
                issuer=f"synai-core:{self.authority.deployment_id}",
                audience=f"synai-broker-reconcile:{authorization['allocation_id']}",
                issued_at=now, deadline=now + REQUEST_LIFETIME_SECONDS,
            )
            try:
                signature = self.authority.sign_reconciliation_request(request)
            except (BrokerError, ValueError) as exc:
                raise DistributedError(
                    "reconciliation_request_invalid", "Reconciliation request could not be signed.", 409,
                ) from exc
            connection.execute(
                "INSERT INTO production_reconciliation_requests(request_id, task_id, allocation_id, mode, "
                "lease_generation, request_json, request_digest, requested_by, state, error_code, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'sent', NULL, ?, ?)",
                (
                    request.request_id, task_id, request.allocation_id, mode, generation,
                    canonical_json(request.to_dict()).decode("utf-8"), request.digest(), operator, now, now,
                ),
            )
            self._audit(connection, task_id, operator, "evidence_requested", {
                "request_id": request.request_id, "mode": mode, "lease_generation": generation,
            }, now)
        return request, signature

    def _fail_request(self, request: ReconciliationRequest, operator: str, code: str) -> dict[str, Any]:
        with self.tasks.transaction() as connection:
            now = self._now()
            connection.execute(
                "UPDATE production_reconciliation_requests SET state = 'failed', error_code = ?, updated_at = ? "
                "WHERE request_id = ? AND state = 'sent'",
                (code, now, request.request_id),
            )
            self._audit(connection, request.task_id, operator, "evidence_unavailable", {
                "request_id": request.request_id, "code": code,
            }, now)
        return {
            "task_id": request.task_id, "request_id": request.request_id, "state": "uncertain",
            "evidence_id": None, "releasable": False, "error_code": code,
        }

    def _record_evidence(
        self, request: ReconciliationRequest, operator: str, reply: object, peer: object,
    ) -> dict[str, Any]:
        try:
            if not isinstance(reply, dict) or set(reply) != {"schema_version", "evidence"} or (
                reply["schema_version"] != 1 or type(reply["schema_version"]) is not int
            ):
                raise BrokerError("reconciliation_evidence_invalid", "Reply envelope is invalid.", 502)
            evidence = validate_evidence_shape(reply["evidence"])
        except BrokerError:
            return self._fail_request(request, operator, "reconciliation_evidence_invalid")
        if not isinstance(peer, str) or not _HASH.fullmatch(peer):
            return self._fail_request(request, operator, "broker_identity_unobserved")
        with self.tasks.transaction() as connection:
            now = self._now()
            current = connection.execute(
                "SELECT state FROM production_reconciliation_requests WHERE request_id = ?",
                (request.request_id,),
            ).fetchone()
            if current is None or current["state"] != "sent":
                raise DistributedError("reconciliation_request_closed", "Reconciliation request is closed.", 409)
            refusal = self._refusal(connection, request, evidence, peer, now)
            now = self._now()
            if refusal in {None, _HISTORY_PENDING} and not self._evidence_current(request, evidence, now):
                refusal = "evidence_stale"
            try:
                connection.execute(
                    "INSERT INTO production_reconciliation_evidence(evidence_id, request_id, task_id, evidence_json, "
                    "evidence_digest, peer_identity, observed_state, releasable, refusal_code, received_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        evidence["evidence_id"], request.request_id, request.task_id,
                        canonical_json(evidence).decode("utf-8"), evidence["evidence_digest"], peer,
                        evidence["observed_state"], int(refusal is None), refusal, now,
                    ),
                )
            except sqlite3.IntegrityError:
                refusal = "reconciliation_evidence_replayed"
            state = "answered" if refusal != "reconciliation_evidence_replayed" else "failed"
            connection.execute(
                "UPDATE production_reconciliation_requests SET state = ?, error_code = ?, updated_at = ? "
                "WHERE request_id = ?",
                (state, refusal, now, request.request_id),
            )
            self._audit(connection, request.task_id, operator, "evidence_received", {
                "request_id": request.request_id, "evidence_id": evidence["evidence_id"],
                "observed_state": evidence["observed_state"], "cleanup_outcome": evidence["cleanup_outcome"],
                "releasable": refusal is None, "refusal_code": refusal, "peer_identity": peer,
            }, now)
        return {
            "task_id": request.task_id, "request_id": request.request_id, "state": "uncertain",
            "evidence_id": None if state == "failed" else evidence["evidence_id"],
            "observed_state": evidence["observed_state"], "cleanup_outcome": evidence["cleanup_outcome"],
            "releasable": refusal is None, "error_code": refusal,
        }

    def _refusal(
        self, connection: sqlite3.Connection, request: ReconciliationRequest, evidence: dict[str, Any],
        peer: str, now: int,
    ) -> str | None:
        """Return why evidence cannot release the slot, or ``None`` when it proves exact removal."""
        bound = request.to_dict()
        if any(evidence[name] != bound[name] for name in (
            "request_id", "mode", "task_id", "allocation_id", "snapshot_digest", "image_digest",
            "resource_profile", "lease_generation",
        )):
            return "evidence_binding_mismatch"
        if self.broker_identity is None or not (
            hmac.compare_digest(peer, self.broker_identity)
            and hmac.compare_digest(evidence["broker_identity"], peer)
        ):
            return "broker_identity_mismatch"
        if not self._evidence_current(request, evidence, now):
            return "evidence_stale"
        if request.mode != "remove":
            return "inspection_only"
        if not proves_release(evidence):
            return _code(evidence["error_code"] or "", "allocation_removal_unproven")
        if evidence["fencing_token_hash"] is None or not hmac.compare_digest(
            evidence["fencing_token_hash"], reconciliation_fence(request.request_id),
        ):
            return "evidence_fence_mismatch"
        row = self.tasks._task(connection, request.task_id)
        if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
            return "worker_cleanup_unresolved"
        return self._record_conflict(connection, request.task_id, evidence)

    @staticmethod
    def _evidence_current(request: ReconciliationRequest, evidence: dict[str, Any], now: int) -> bool:
        observed_at = evidence["observed_at"]
        return (
            request.issued_at - MAX_CLOCK_SKEW_SECONDS <= observed_at <= now + MAX_CLOCK_SKEW_SECONDS
            and observed_at < request.deadline and now < request.deadline
            and now - observed_at <= MAX_EVIDENCE_AGE_SECONDS
        )

    def _record_conflict(
        self, connection: sqlite3.Connection, task_id: str, evidence: dict[str, Any],
    ) -> str | None:
        """Cross-check releasable evidence against Core's own durable claim and evidence history."""
        limit = connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, min(limit, HISTORY_SQLITE_LENGTH_LIMIT))
        try:
            refusal = self._claim_conflict(connection, task_id, evidence)
            if refusal is not None:
                return refusal
            scan = _HistoryScan(contextlib.nullcontext(connection), connection, 0)
            return self._history_batch(scan, task_id, evidence["container_id"])
        except sqlite3.DataError as exc:
            if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
                raise
            return "reconciliation_history_invalid"
        finally:
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, limit)

    @staticmethod
    def _claim_conflict(
        connection: sqlite3.Connection, task_id: str, evidence: dict[str, Any],
    ) -> str | None:
        rows = connection.execute(
            "SELECT c.claim_id, c.operation_id, c.state, substr(o.kind, 1, 65) AS kind, "
            "o.state AS operation_state, substr(o.claim_id, 1, 33) AS bound_claim_id, "
            "o.task_id AS operation_task_id, a.acknowledged_at "
            "FROM broker_claims c "
            "LEFT JOIN production_task_operations o ON o.operation_id = c.operation_id "
            "LEFT JOIN broker_claim_acknowledgements a ON a.claim_id = c.claim_id "
            "WHERE c.task_id = ? LIMIT ?",
            (task_id, MAX_OPERATIONS_PER_TASK + 1),
        ).fetchall()
        claims = {item["claim_id"]: item for item in rows}
        if (
            len(rows) > MAX_OPERATIONS_PER_TASK or len(claims) != len(rows)
            or any(item["bound_claim_id"] != item["claim_id"] or item["operation_task_id"] != task_id
                   for item in rows)
            or any(not isinstance(item["kind"], str) or not _CODE.fullmatch(item["kind"]) for item in rows)
        ):
            return "reconciliation_history_invalid"
        operations = connection.execute(
            "SELECT o.operation_id, substr(o.claim_id, 1, 33) AS claim_id, o.state, c.claim_id AS recorded_claim_id, "
            "c.task_id AS claim_task_id FROM production_task_operations o "
            "LEFT JOIN broker_claims c ON c.operation_id = o.operation_id "
            "WHERE o.task_id = ? LIMIT ?",
            (task_id, MAX_OPERATIONS_PER_TASK + 1),
        ).fetchall()
        if len(operations) > MAX_OPERATIONS_PER_TASK:
            return "reconciliation_history_invalid"
        if any(
            (item["claim_id"] is not None or item["recorded_claim_id"] is not None
             or item["state"] in {"claimed", "dispatched", "completed", "uncertain"})
            and (item["claim_id"] is None or item["claim_id"] != item["recorded_claim_id"]
                 or item["claim_task_id"] != task_id)
            for item in operations
        ):
            return "operation_claim_mismatch"
        if any(item["state"] == "issued" for item in claims.values()):
            return "operation_active"
        reported = {item["claim_id"]: item for item in evidence["operations"]}
        if len(reported) != len(evidence["operations"]):
            return "evidence_operation_unknown"
        for claim_id, item in reported.items():
            known = claims.get(claim_id)
            if known is None or known["operation_id"] != item["operation_id"] or known["kind"] != item["kind"]:
                return "evidence_operation_unknown"
        def acknowledged(known: Any) -> bool:
            # Durable even after a running claim is revoked or made uncertain.
            return (
                known["acknowledged_at"] is not None
                or known["state"] in {"running", "completed"}
                or known["operation_state"] == "completed"
            )

        for claim_id, known in claims.items():
            # Core saw the Broker acknowledge these; the Broker must account for each of them.
            if acknowledged(known) and claim_id not in reported:
                return "evidence_operation_missing"
        container_started = any(known["kind"] == "start" and acknowledged(known) for known in claims.values())
        if evidence["container_id"] is None and (
            container_started or any(item["kind"] == "start" for item in evidence["operations"])
        ):
            return "evidence_container_inconsistent"
        return None

    @staticmethod
    def _history_evidence(row: sqlite3.Row) -> dict[str, Any]:
        raw = row["evidence_json"]
        if (
            not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_EVIDENCE_BYTES
            or not isinstance(row["observed_state"], str) or len(row["observed_state"]) > 64
            or (row["refusal_code"] is not None and (
                not isinstance(row["refusal_code"], str) or len(row["refusal_code"]) > 64
            ))
        ):
            raise ValueError("Invalid evidence size")
        evidence = validate_evidence_shape(json.loads(raw))
        if (
            canonical_json(evidence).decode("utf-8") != raw
            or evidence["evidence_id"] != row["evidence_id"]
            or not hmac.compare_digest(evidence["evidence_digest"], row["evidence_digest"])
            or evidence["observed_state"] != row["observed_state"]
        ):
            raise ValueError("Inconsistent historical evidence")
        return evidence

    @staticmethod
    def _history_request(row: sqlite3.Row) -> ReconciliationRequest:
        raw = row["request_json"]
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_EVIDENCE_BYTES:
            raise ValueError("Invalid request size")
        request = ReconciliationRequest.from_dict(json.loads(raw))
        request.validate(request.issued_at)
        if (
            canonical_json(request.to_dict()).decode("utf-8") != raw
            or not hmac.compare_digest(request.digest(), row["request_digest"])
            or any(getattr(request, name) != row[name] for name in (
                "request_id", "task_id", "allocation_id", "mode", "lease_generation",
            ))
        ):
            raise ValueError("Inconsistent historical request")
        return request

    def _history_batch(self, scan: _HistoryScan, task_id: str, container_id: str | None) -> str | None:
        remaining = HISTORY_BATCH_ROWS
        if scan.stage == "evidence":
            cursor_clause = " AND e.rowid > ?" if scan.cursor is not None else ""
            parameters = (MAX_EVIDENCE_BYTES + 1, task_id)
            if scan.cursor is not None:
                parameters += (scan.cursor,)
            parameters += (remaining + 1,)
            rows = scan.connection.execute(
                "SELECT e.rowid, e.evidence_id, e.request_id, substr(e.evidence_json, 1, ?) AS evidence_json, "
                "e.evidence_digest, substr(e.observed_state, 1, 65) AS observed_state, "
                "substr(e.refusal_code, 1, 65) AS refusal_code, r.task_id AS request_task_id, "
                "r.allocation_id, r.mode, r.lease_generation, "
                "a.snapshot_digest AS authorized_snapshot_digest, a.image_digest AS authorized_image_digest, "
                "a.resource_profile_id AS authorized_resource_profile "
                "FROM production_reconciliation_evidence e "
                "LEFT JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
                "LEFT JOIN broker_task_authorizations a ON a.task_id = r.task_id "
                f"WHERE e.task_id = ?{cursor_clause} ORDER BY e.rowid LIMIT ?",
                parameters,
            ).fetchall()
            for row in rows[:remaining]:
                try:
                    if row["request_task_id"] != task_id:
                        raise ValueError("Evidence request is not bound to the task")
                    previous = self._history_evidence(row)
                    if any(previous[name] != expected for name, expected in (
                        ("request_id", row["request_id"]), ("task_id", task_id),
                        ("allocation_id", row["allocation_id"]), ("mode", row["mode"]),
                        ("lease_generation", row["lease_generation"]),
                        ("snapshot_digest", row["authorized_snapshot_digest"]),
                        ("image_digest", row["authorized_image_digest"]),
                        ("resource_profile", row["authorized_resource_profile"]),
                    )):
                        raise ValueError("Evidence is not bound to its request and authorization")
                    earlier = previous["container_id"]
                except (BrokerError, ValueError, TypeError, RecursionError, UnicodeError):
                    return "reconciliation_history_invalid"
                if earlier is not None and earlier != container_id:
                    return "evidence_container_inconsistent"
                scan.cursor = row["rowid"]
            if len(rows) > remaining:
                return _HISTORY_PENDING
            remaining -= len(rows)
            scan.stage = "requests"
        if not remaining:
            return _HISTORY_PENDING
        rows = scan.connection.execute(
            "SELECT r.request_id, r.task_id, r.allocation_id, r.mode, r.lease_generation, "
            "substr(r.request_json, 1, ?) AS request_json, r.request_digest, r.state, "
            "e.evidence_id, e.task_id AS evidence_task_id, "
            "a.allocation_id AS authorized_allocation_id, a.snapshot_digest AS authorized_snapshot_digest, "
            "a.image_digest AS authorized_image_digest, a.resource_profile_id AS authorized_resource_profile "
            "FROM production_reconciliation_requests r "
            "LEFT JOIN production_reconciliation_evidence e ON e.request_id = r.request_id "
            "LEFT JOIN broker_task_authorizations a ON a.task_id = r.task_id "
            "WHERE r.task_id = ? AND r.lease_generation > ? ORDER BY r.lease_generation LIMIT ?",
            (MAX_EVIDENCE_BYTES + 1, task_id, scan.request_cursor, remaining + 1),
        ).fetchall()
        for row in rows[:remaining]:
            try:
                request = self._history_request(row)
                if (
                    (row["state"] == "answered") != (row["evidence_id"] is not None)
                    or (row["evidence_id"] is not None and row["evidence_task_id"] != task_id)
                    or any(getattr(request, name) != expected for name, expected in (
                        ("allocation_id", row["authorized_allocation_id"]),
                        ("snapshot_digest", row["authorized_snapshot_digest"]),
                        ("image_digest", row["authorized_image_digest"]),
                        ("resource_profile", row["authorized_resource_profile"]),
                    ))
                ):
                    raise ValueError("Inconsistent historical request or authorization")
            except (BrokerError, ValueError, TypeError, RecursionError, UnicodeError):
                return "reconciliation_history_invalid"
            scan.request_cursor = row["lease_generation"]
        return _HISTORY_PENDING if len(rows) > remaining else None

    # -- operator decision ----------------------------------------------------------------

    def decide(
        self, task_id: str, *, project_id: str, evidence_id: str, decision: str, idempotency_key: str,
        principal_token_hash: str, confirm_task_id: str,
    ) -> dict[str, Any]:
        operator = principal_digest(principal_token_hash)
        self._confirm(task_id, confirm_task_id)
        if decision not in {"release", "retain"}:
            raise DistributedError("reconciliation_decision_invalid", "Decision must be release or retain.", 422)
        if not isinstance(evidence_id, str) or not _ID.fullmatch(evidence_id):
            raise DistributedError("evidence_not_found", "Reconciliation evidence was not found.", 404)
        if not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
            raise DistributedError("idempotency_key_invalid", "Idempotency key is invalid.", 422)
        digest = hashlib.sha256(canonical_json({
            "task_id": task_id, "evidence_id": evidence_id, "decision": decision,
        })).hexdigest()
        if decision == "release":
            return self._release_with_history(task_id, project_id, evidence_id, idempotency_key, operator, digest)
        with self.tasks.transaction() as connection, _bounded_history_reads(connection):
            outcome, refusal = self._decision_locked(
                connection, task_id, project_id, evidence_id, decision, idempotency_key, operator, digest,
            )
        if refusal is not None:
            raise DistributedError(refusal, "Reconciliation evidence cannot release this task.", 409)
        assert outcome is not None
        return outcome

    def _decision_locked(
        self, connection: sqlite3.Connection, task_id: str, project_id: str, evidence_id: str,
        decision: str, idempotency_key: str, operator: str, digest: str, *,
        history_verified: bool = False, history_refusal: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        now = self._now()
        row = self._operator_task(connection, task_id, project_id, operator)
        existing = connection.execute(
            "SELECT task_id, request_digest, outcome_json FROM production_reconciliation_decisions "
            "WHERE idempotency_key = ?", (idempotency_key,),
        ).fetchone()
        if existing is not None:
            if existing["task_id"] != task_id or not hmac.compare_digest(existing["request_digest"], digest):
                raise DistributedError(
                    "idempotency_conflict", "Idempotency key was used for a different decision.", 409,
                )
            return {**json.loads(existing["outcome_json"]), "idempotent": True}, None
        stored = self._stored_evidence(connection, task_id, evidence_id)
        if stored is None:
            raise DistributedError("evidence_not_found", "Reconciliation evidence was not found.", 404)
        refusal = None
        if decision == "release":
            refusal = self._release_refusal(connection, row, stored, self._now(), history_verified=history_verified)
            if refusal is None:
                refusal = history_refusal
            if refusal is None:
                now = self._now()
                if not 0 <= now - stored["received_at"] <= DECISION_WINDOW_SECONDS:
                    refusal = "reconciliation_evidence_expired"
                else:
                    self.tasks.release_after_verified_removal(connection, task_id, {
                        "reconciled": True, "failure_code": row["failure_code"], "evidence_id": evidence_id,
                        "request_id": stored["request_id"], "decided_by": operator,
                    }, now)
        outcome = None
        if refusal is None:
            outcome = {
                "task_id": task_id, "evidence_id": evidence_id, "decision": decision,
                "state": "failed" if decision == "release" else row["state"],
                "released": decision == "release", "idempotent": False,
            }
            connection.execute(
                "INSERT INTO production_reconciliation_decisions(idempotency_key, task_id, evidence_id, decision, "
                "decided_by, request_digest, outcome_json, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    idempotency_key, task_id, evidence_id, decision, operator, digest,
                    canonical_json({key: value for key, value in outcome.items() if key != "idempotent"}).decode("utf-8"),
                    now,
                ),
            )
        if refusal != _HISTORY_PENDING:
            self._audit(connection, task_id, operator, "decision_" + decision, {
                "evidence_id": evidence_id, "refusal_code": refusal,
                "released": refusal is None and decision == "release",
            }, now)
        return outcome, refusal

    def _release_with_history(
        self, task_id: str, project_id: str, evidence_id: str, idempotency_key: str, operator: str, digest: str,
    ) -> dict[str, Any]:
        if not self._history_lock.acquire(blocking=False):
            raise DistributedError("reconciliation_history_busy", "History validation is busy; retry.", 503)
        key = (project_id, task_id, evidence_id, operator, idempotency_key)
        keep = False
        try:
            now = time.monotonic()
            for old_key, old in list(self._history_scans.items()):
                if now - old.last_used > HISTORY_SCAN_IDLE_SECONDS:
                    self._drop_history_scan(old_key)
            scan = self._history_scans.get(key)
            if scan is None:
                if len(self._history_scans) >= MAX_HISTORY_SCANS:
                    raise DistributedError("reconciliation_history_busy", "History validation is busy; retry.", 503)
                manager = self.database.connect(check_same_thread=False)
                connection = manager.__enter__()
                scan = _HistoryScan(manager, connection, connection.execute("PRAGMA data_version").fetchone()[0])
                self._history_scans[key] = scan
                connection.setlimit(
                    sqlite3.SQLITE_LIMIT_LENGTH,
                    min(connection.getlimit(sqlite3.SQLITE_LIMIT_LENGTH), HISTORY_SQLITE_LENGTH_LIMIT),
                )
            scan.last_used = now
            connection = scan.connection
            version = connection.execute("PRAGMA data_version").fetchone()[0]
            if version != scan.version:
                scan.version, scan.cursor, scan.request_cursor, scan.stage = version, None, 0, "evidence"
            row = self._operator_task(connection, task_id, project_id, operator)
            existing = connection.execute(
                "SELECT 1 FROM production_reconciliation_decisions WHERE idempotency_key = ?", (idempotency_key,),
            ).fetchone()
            stored = self._stored_evidence(connection, task_id, evidence_id)
            if stored is None and existing is None:
                raise DistributedError("evidence_not_found", "Reconciliation evidence was not found.", 404)
            preliminary = None if stored is None else self._release_refusal(
                connection, row, stored, self._now(), history_verified=True,
            )
            checked = existing is None and preliminary is None and stored is not None
            history_refusal = None
            if checked:
                evidence = self._history_evidence(stored)
                history_refusal = self._history_batch(scan, task_id, evidence["container_id"])
                if history_refusal == _HISTORY_PENDING:
                    if connection.execute("PRAGMA data_version").fetchone()[0] != scan.version:
                        scan.version = connection.execute("PRAGMA data_version").fetchone()[0]
                        scan.cursor, scan.request_cursor, scan.stage = None, 0, "evidence"
                    keep = True
                    raise DistributedError(_HISTORY_PENDING, "Continue validating reconciliation history.", 409)
            connection.execute("BEGIN IMMEDIATE")
            try:
                version = connection.execute("PRAGMA data_version").fetchone()[0]
                if checked and version != scan.version:
                    connection.rollback()
                    scan.version, scan.cursor, scan.request_cursor, scan.stage = version, None, 0, "evidence"
                    keep = True
                    raise DistributedError(_HISTORY_PENDING, "History changed; validation must restart.", 409)
                outcome, refusal = self._decision_locked(
                    connection, task_id, project_id, evidence_id, "release", idempotency_key, operator, digest,
                    history_verified=checked, history_refusal=history_refusal,
                )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            if refusal is not None:
                raise DistributedError(refusal, "Reconciliation evidence cannot release this task.", 409)
            assert outcome is not None
            return outcome
        except sqlite3.DataError as exc:
            if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
                raise
            raise DistributedError(
                "reconciliation_history_invalid", "Reconciliation history failed integrity checks.", 409,
            ) from exc
        finally:
            if not keep:
                self._drop_history_scan(key)
            self._history_lock.release()

    def _drop_history_scan(self, key: tuple[str, str, str, str, str]) -> None:
        scan = self._history_scans.pop(key, None)
        if scan is not None:
            scan.manager.__exit__(None, None, None)

    def _release_refusal(
        self, connection: sqlite3.Connection, row: sqlite3.Row, stored: sqlite3.Row, now: int, *,
        history_verified: bool = False,
    ) -> str | None:
        if row["state"] != "uncertain":
            return "task_not_uncertain"
        if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
            return "worker_cleanup_unresolved"
        if row["owner_expires_at"] is not None and row["owner_expires_at"] > now:
            return "task_owner_conflict"
        if not stored["releasable"] and stored["refusal_code"] != _HISTORY_PENDING:
            return "reconciliation_evidence_insufficient"
        latest = connection.execute(
            "SELECT request_id FROM production_reconciliation_requests WHERE task_id = ? "
            "ORDER BY lease_generation DESC LIMIT 1",
            (row["task_id"],),
        ).fetchone()
        if latest is None or latest["request_id"] != stored["request_id"]:
            return "reconciliation_evidence_superseded"
        if not 0 <= now - stored["received_at"] <= DECISION_WINDOW_SECONDS:
            return "reconciliation_evidence_expired"
        # Re-validate the stored record and Core's durable state at decision time.
        try:
            evidence = self._history_evidence(stored)
            request = self._history_request(stored)
        except (BrokerError, ValueError, TypeError, RecursionError, UnicodeError):
            return "reconciliation_evidence_invalid"
        if not self._evidence_current(request, evidence, stored["received_at"]):
            return "evidence_stale"
        if (
            not hmac.compare_digest(evidence["evidence_digest"], stored["evidence_digest"])
            or evidence["evidence_id"] != stored["evidence_id"]
            or not proves_release(evidence)
            or self.broker_identity is None
            or not hmac.compare_digest(stored["peer_identity"], self.broker_identity)
            or not hmac.compare_digest(evidence["broker_identity"], stored["peer_identity"])
            or stored["request_state"] != "answered"
            or any(evidence[name] != getattr(request, name) for name in (
                "request_id", "mode", "task_id", "allocation_id", "snapshot_digest", "image_digest",
                "resource_profile", "lease_generation",
            ))
            or not hmac.compare_digest(
                evidence["fencing_token_hash"] or "", reconciliation_fence(request.request_id),
            )
        ):
            return "reconciliation_evidence_invalid"
        authorization = connection.execute(
            "SELECT allocation_id, snapshot_digest, image_digest, resource_profile_id "
            "FROM broker_task_authorizations WHERE task_id = ?", (row["task_id"],),
        ).fetchone()
        if authorization is None or any(authorization[column] != evidence[field] for column, field in (
            ("allocation_id", "allocation_id"), ("snapshot_digest", "snapshot_digest"),
            ("image_digest", "image_digest"), ("resource_profile_id", "resource_profile"),
        )):
            return "evidence_binding_mismatch"
        if history_verified:
            return self._claim_conflict(connection, row["task_id"], evidence)
        return self._record_conflict(connection, row["task_id"], evidence)

    # -- helpers --------------------------------------------------------------------------

    @staticmethod
    def _stored_evidence(connection: sqlite3.Connection, task_id: str, evidence_id: str) -> sqlite3.Row | None:
        return connection.execute(
            f"SELECT {_EVIDENCE_COLUMNS}, r.lease_generation, r.mode, r.allocation_id, "
            "substr(r.request_json, 1, ?) AS request_json, r.request_digest, r.state AS request_state "
            "FROM production_reconciliation_evidence e "
            "JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
            "WHERE e.evidence_id = ? AND e.task_id = ? AND r.task_id = e.task_id",
            (MAX_EVIDENCE_BYTES + 1, MAX_EVIDENCE_BYTES + 1, evidence_id, task_id),
        ).fetchone()

    def _operator_task(
        self, connection: sqlite3.Connection, task_id: str, project_id: str, operator: str,
    ) -> sqlite3.Row:
        row = self.tasks._task(connection, task_id)
        if row["project_id"] != project_id or not hmac.compare_digest(row["principal_digest"], operator):
            raise DistributedError("task_not_found", "Production task was not found.", 404)
        return row

    def _authorization(self, connection: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row:
        authorization = connection.execute(
            "SELECT allocation_id, snapshot_id, snapshot_digest, image_digest, resource_profile_id "
            "FROM broker_task_authorizations WHERE task_id = ?",
            (row["task_id"],),
        ).fetchone()
        if authorization is None:
            raise DistributedError(
                "reconciliation_authority_missing", "Task has no Broker allocation record to reconcile.", 409,
            )
        if (
            authorization["snapshot_id"] != row["snapshot_id"]
            or authorization["snapshot_digest"] != row["manifest_digest"]
            or authorization["image_digest"] != row["image_digest"]
        ):
            raise DistributedError(
                "reconciliation_record_inconsistent", "Durable task and allocation records disagree.", 409,
            )
        return authorization

    @staticmethod
    def _confirm(task_id: str, confirm_task_id: str) -> None:
        if not isinstance(confirm_task_id, str) or not hmac.compare_digest(confirm_task_id, task_id):
            raise DistributedError(
                "reconciliation_confirmation_mismatch", "Confirmation does not name this exact task.", 422,
            )

    @staticmethod
    def _audit(
        connection: sqlite3.Connection, task_id: str, actor: str, action: str, detail: dict[str, Any], now: int,
    ) -> None:
        connection.execute(
            "INSERT INTO production_reconciliation_audit(task_id, actor, action, detail_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (task_id, actor, action, canonical_json(detail).decode("utf-8"), now),
        )

    def _evidence_summary(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            evidence = self._history_evidence(row)
        except (BrokerError, ValueError, TypeError, RecursionError, UnicodeError) as exc:
            raise DistributedError(
                "reconciliation_history_invalid", "Reconciliation history failed integrity checks.", 409,
            ) from exc
        return {
            "evidence_id": row["evidence_id"], "request_id": row["request_id"],
            "lease_generation": row["lease_generation"], "mode": evidence.get("mode"),
            "observed_state": row["observed_state"], "cleanup_outcome": evidence.get("cleanup_outcome"),
            "container_id": evidence.get("container_id"), "ownership_verified": evidence.get("ownership_verified"),
            "broker_task_state": evidence.get("task_state"), "broker_slot_state": evidence.get("slot_state"),
            "error_code": evidence.get("error_code"), "releasable": bool(row["releasable"]),
            "refusal_code": row["refusal_code"], "peer_identity": row["peer_identity"],
            "received_at": row["received_at"],
        }

    def _now(self) -> int:
        return int(self._clock())


def _code(value: str, default: str) -> str:
    return value if isinstance(value, str) and _CODE.fullmatch(value) else default

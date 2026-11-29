"""Phase 13F-D operator reconciliation of ``uncertain`` production tasks.

An uncertain task keeps the global execution slot until the Broker, reached over the
existing mutual-TLS transport, returns exact-allocation evidence that Core can bind to its
own signed request and durable records. Core never fabricates evidence: it only signs a
request, verifies what the authenticated Broker peer returned and, on an explicit
operator decision, settles the task as ``failed`` without replaying any work.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from typing import Any, Callable, Protocol

from synai.broker.protocol import BrokerError, canonical_json
from synai.broker.reconciliation import (
    MAX_CLOCK_SKEW_SECONDS,
    MAX_EVIDENCE_AGE_SECONDS,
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
from synai.web.distributed import DistributedError
from synai.web.task_authority import ProductionTaskAuthority, principal_digest

REQUEST_LIFETIME_SECONDS = 60
# Releasable evidence must be acted on promptly; afterwards a fresh Broker observation is required.
DECISION_WINDOW_SECONDS = 900
MAX_AUDIT_ROWS = 50
MAX_HISTORY_ROWS = 50
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_ID = re.compile(r"[a-f0-9]{32}\Z")
_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_UNRESOLVED_OPERATION_STATES = ("intent", "claimed", "dispatched", "uncertain")


class ReconciliationTransport(Protocol):
    async def reconcile(self, request: dict[str, Any], signature: str) -> tuple[dict[str, Any], str]: ...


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

    # -- read-only inspection -------------------------------------------------------------

    def inspect(self, task_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            row = self.tasks._task(connection, task_id)
            now = self._now()
            authorization = connection.execute(
                "SELECT allocation_id, snapshot_digest, image_digest, resource_profile_id, revoked_at "
                "FROM broker_task_authorizations WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            operations = [dict(item) for item in connection.execute(
                "SELECT operation_id, sequence, kind, state, claim_id, error_code FROM production_task_operations "
                "WHERE task_id = ? ORDER BY sequence",
                (task_id,),
            )]
            claims = [dict(item) for item in connection.execute(
                "SELECT claim_id, operation_id, generation, state FROM broker_claims WHERE task_id = ? "
                "ORDER BY issued_at, rowid",
                (task_id,),
            )]
            request_rows = connection.execute(
                "SELECT request_id, mode, lease_generation, state, error_code, requested_by, created_at, updated_at "
                "FROM production_reconciliation_requests WHERE task_id = ? ORDER BY lease_generation DESC LIMIT ?",
                (task_id, MAX_HISTORY_ROWS + 1),
            ).fetchall()
            requests = [dict(item) for item in reversed(request_rows[:MAX_HISTORY_ROWS])]
            requests_truncated = len(request_rows) > MAX_HISTORY_ROWS
            earliest_generation = requests[0]["lease_generation"] if requests else 0
            evidence_page = connection.execute(
                "SELECT e.*, r.lease_generation FROM production_reconciliation_evidence e "
                "JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
                "WHERE r.task_id = ? AND r.lease_generation >= ? AND e.task_id = r.task_id "
                "ORDER BY r.lease_generation DESC LIMIT ?",
                (task_id, earliest_generation, MAX_HISTORY_ROWS),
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
                "SELECT audit_id, actor, action, detail_json, created_at FROM production_reconciliation_audit "
                "WHERE task_id = ? ORDER BY audit_id DESC LIMIT ?",
                (task_id, MAX_AUDIT_ROWS),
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
        audit = [{**dict(item), "detail": json.loads(item["detail_json"])} for item in audit_rows]
        for item in audit:
            item.pop("detail_json")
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
                "broker_evidence": self.broker_identity is not None
                and not isinstance(self.transport, DisabledBrokerTransport),
                "allocation_removal": self.allow_removal,
            },
        }

    # -- Broker evidence ------------------------------------------------------------------

    async def request_evidence(
        self, task_id: str, *, mode: str, principal_token_hash: str, confirm_task_id: str,
    ) -> dict[str, Any]:
        operator = principal_digest(principal_token_hash)
        if mode not in {"inspect", "remove"}:
            raise DistributedError("reconciliation_mode_invalid", "Reconciliation mode is invalid.", 422)
        self._confirm(task_id, confirm_task_id)
        if self.broker_identity is None or isinstance(self.transport, DisabledBrokerTransport):
            # Refused before the write-ahead: no generation is consumed and nothing reaches a Broker.
            raise DistributedError(
                "production_broker_not_qualified",
                "Fresh Broker evidence is unavailable until the production Broker is qualified.", 503,
            )
        if mode == "remove" and not self.allow_removal:
            raise DistributedError(
                "reconciliation_removal_not_authorized",
                "Broker allocation removal is not authorized for this deployment.", 403,
            )
        request, signature = self._write_ahead(task_id, mode, operator)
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

    def _write_ahead(self, task_id: str, mode: str, operator: str) -> tuple[ReconciliationRequest, str]:
        with self.tasks.transaction() as connection:
            now = self._now()
            row = self.tasks._task(connection, task_id)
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
                "SELECT request_json FROM production_reconciliation_requests WHERE task_id = ? AND state = 'sent' "
                "ORDER BY lease_generation DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if pending is not None and json.loads(pending["request_json"])["deadline"] > now:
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
            if refusal is None and not self._evidence_current(request, evidence, now):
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
            and now - observed_at <= MAX_EVIDENCE_AGE_SECONDS
        )

    def _record_conflict(
        self, connection: sqlite3.Connection, task_id: str, evidence: dict[str, Any],
    ) -> str | None:
        """Cross-check releasable evidence against Core's own durable claim and evidence history."""
        claims = {
            item["claim_id"]: item for item in connection.execute(
                "SELECT c.claim_id, c.operation_id, c.state, o.kind, o.state AS operation_state, "
                "a.acknowledged_at FROM broker_claims c "
                "LEFT JOIN production_task_operations o ON o.claim_id = c.claim_id "
                "LEFT JOIN broker_claim_acknowledgements a ON a.claim_id = c.claim_id "
                "WHERE c.task_id = ?",
                (task_id,),
            )
        }
        if any(item["state"] == "issued" for item in claims.values()):
            return "operation_active"
        reported = {item["claim_id"]: item for item in evidence["operations"]}
        for claim_id, item in reported.items():
            known = claims.get(claim_id)
            if known is None or known["operation_id"] != item["operation_id"]:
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
        for previous in connection.execute(
            "SELECT evidence_json FROM production_reconciliation_evidence WHERE task_id = ?", (task_id,),
        ):
            earlier = json.loads(previous["evidence_json"]).get("container_id")
            if earlier is not None and earlier != evidence["container_id"]:
                return "evidence_container_inconsistent"
        return None

    # -- operator decision ----------------------------------------------------------------

    def decide(
        self, task_id: str, *, evidence_id: str, decision: str, idempotency_key: str,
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
        refusal: str | None = None
        with self.tasks.transaction() as connection:
            now = self._now()
            existing = connection.execute(
                "SELECT task_id, request_digest, outcome_json FROM production_reconciliation_decisions "
                "WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["task_id"] != task_id or not hmac.compare_digest(existing["request_digest"], digest):
                    raise DistributedError(
                        "idempotency_conflict", "Idempotency key was used for a different decision.", 409,
                    )
                return {**json.loads(existing["outcome_json"]), "idempotent": True}
            row = self.tasks._task(connection, task_id)
            stored = connection.execute(
                "SELECT e.*, r.lease_generation FROM production_reconciliation_evidence e "
                "JOIN production_reconciliation_requests r ON r.request_id = e.request_id "
                "WHERE e.evidence_id = ? AND e.task_id = ?",
                (evidence_id, task_id),
            ).fetchone()
            if stored is None:
                raise DistributedError("evidence_not_found", "Reconciliation evidence was not found.", 404)
            if decision == "release":
                now = self._now()
                refusal = self._release_refusal(connection, row, stored, now)
                if refusal is None:
                    now = self._now()
                    if not 0 <= now - stored["received_at"] <= DECISION_WINDOW_SECONDS:
                        refusal = "reconciliation_evidence_expired"
                    else:
                        self.tasks.release_after_verified_removal(connection, task_id, {
                            "reconciled": True, "failure_code": row["failure_code"], "evidence_id": evidence_id,
                            "request_id": stored["request_id"], "decided_by": operator,
                        }, now)
            if refusal is None:
                outcome = {
                    "task_id": task_id, "evidence_id": evidence_id, "decision": decision,
                    "state": "failed" if decision == "release" else row["state"],
                    "released": decision == "release",
                }
                connection.execute(
                    "INSERT INTO production_reconciliation_decisions(idempotency_key, task_id, evidence_id, decision, "
                    "decided_by, request_digest, outcome_json, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        idempotency_key, task_id, evidence_id, decision, operator, digest,
                        canonical_json(outcome).decode("utf-8"), now,
                    ),
                )
            self._audit(connection, task_id, operator, "decision_" + decision, {
                "evidence_id": evidence_id, "refusal_code": refusal, "released": refusal is None and decision == "release",
            }, now)
        if refusal is not None:
            raise DistributedError(refusal, "Reconciliation evidence cannot release this task.", 409)
        return {**outcome, "idempotent": False}

    def _release_refusal(
        self, connection: sqlite3.Connection, row: sqlite3.Row, stored: sqlite3.Row, now: int,
    ) -> str | None:
        if row["state"] != "uncertain":
            return "task_not_uncertain"
        if row["failure_code"] in {"worker_cleanup_unresolved", "restart_execution_unresolved"}:
            return "worker_cleanup_unresolved"
        if row["owner_expires_at"] is not None and row["owner_expires_at"] > now:
            return "task_owner_conflict"
        if not stored["releasable"]:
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
            evidence = validate_evidence_shape(json.loads(stored["evidence_json"]))
        except (BrokerError, ValueError):
            return "reconciliation_evidence_invalid"
        if (
            not hmac.compare_digest(evidence["evidence_digest"], stored["evidence_digest"])
            or evidence["evidence_id"] != stored["evidence_id"]
            or not proves_release(evidence)
            or self.broker_identity is None
            or not hmac.compare_digest(stored["peer_identity"], self.broker_identity)
        ):
            return "reconciliation_evidence_invalid"
        authorization = connection.execute(
            "SELECT allocation_id FROM broker_task_authorizations WHERE task_id = ?", (row["task_id"],),
        ).fetchone()
        if authorization is None or authorization["allocation_id"] != evidence["allocation_id"]:
            return "evidence_binding_mismatch"
        return self._record_conflict(connection, row["task_id"], evidence)

    # -- helpers --------------------------------------------------------------------------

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

    @staticmethod
    def _evidence_summary(row: sqlite3.Row) -> dict[str, Any]:
        evidence = json.loads(row["evidence_json"])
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

"""Deterministic restricted Broker double for Phase 13F-B Core integration tests.

It mirrors the ordering of ``BrokerService.dispatch``: claim signature verification,
kind/argument digest checks, Core live-lease validation, Core start marking, scoped
execution, Core durable result validation, then reply.  It runs no processes or
containers and is *not* production sandbox evidence.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import inspect
import time
from collections.abc import Callable
from typing import Any

from synai.broker.operations import validate_claim_operation
from synai.broker.protocol import BrokerError, TaskClaim, canonical_json, verify_claim
from synai.broker.reconciliation import (
    ReconciliationRequest,
    reconciliation_fence,
    seal_evidence,
    verify_reconciliation_request,
)
from synai.web.broker_adapter import (
    BrokerTransportInterrupted,
    BrokerTransportRejected,
    BrokerTransportUnavailable,
)
from synai.web.broker_authority import CoreBrokerAuthority
from synai.web.distributed import DistributedError

async def _call(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke an in-process authority or an awaitable HTTP authority shim."""
    value = function(*args, **kwargs)
    return await value if inspect.isawaitable(value) else value


Verifier = Callable[[dict[str, bytes], list[str]], tuple[int, str, str]]


class FakeBroker:
    def __init__(self, authority: CoreBrokerAuthority) -> None:
        self.authority = authority
        self.tasks: dict[str, dict[str, Any]] = {}
        self.faults: dict[str, str] = {}
        self.verifier: Verifier = lambda files, argv: (0, "ok\n", "")
        self.seen_claims: set[str] = set()
        self.log: list[tuple[str, str]] = []
        self.requests: list[dict[str, Any]] = []
        self.hook: Callable[[str], None] | None = None
        self.result_override: dict[str, dict[str, Any]] = {}
        # Broker-side durable state mirrored for Phase 13F-D reconciliation.
        self.identity = "d" * 64
        self.operations: dict[str, dict[str, dict[str, Any]]] = {}
        self.fences: dict[str, int] = {}
        self.reconcile_fault: str | None = None
        self.reconcile_requests: list[tuple[dict[str, Any], str]] = []
        self.seen_reconciliations: set[str] = set()
        self.evidence_override: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        self.clock: Callable[[], float] = time.time

    async def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(request)
        kind = request.get("kind")
        fault = self.faults.get(kind) or self.faults.get("*")
        if fault == "unavailable":
            raise BrokerTransportUnavailable("broker_unreachable")
        if fault == "hang":
            await asyncio.sleep(3600)
        try:
            claim = TaskClaim.from_dict(request["claim"])
            signature = request["claim_signature"]
            verify_claim(claim, signature, self.authority.public_key)
            if kind != claim.tool_kind:
                raise BrokerError("operation_claim_mismatch", "kind", 403)
            arguments = validate_claim_operation(claim.tool_kind, kind, request["arguments"])
            digest = hashlib.sha256(canonical_json(arguments)).hexdigest()
            if not hmac.compare_digest(digest, claim.arguments_digest):
                raise BrokerError("operation_arguments_mismatch", "arguments", 403)
            if claim.claim_id in self.seen_claims:
                raise BrokerError("claim_replayed", "replay", 409)
            if claim.lease_generation < self.fences.get(claim.task_id, 0):
                raise BrokerError("stale_fence", "superseded", 409)
            self.seen_claims.add(claim.claim_id)
            self.fences[claim.task_id] = max(self.fences.get(claim.task_id, 0), claim.lease_generation)
            if await _call(self.authority.validate_live_claim, claim, signature) is not True:
                raise BrokerError("stale_fence", "stale", 409)
            if fault == "refuse_admission":
                raise BrokerError("execution_unavailable", "readiness", 503)
            await _call(self.authority.mark_operation_running, claim, signature)
            record = {
                "operation_id": claim.operation_id, "claim_id": claim.claim_id, "kind": kind, "state": "running",
            }
            self.operations.setdefault(claim.task_id, {})[claim.claim_id] = record
            if kind == "start" and claim.task_id in self.tasks:
                # Mirrors the Broker's write-ahead container reservation before creation.
                self.tasks[claim.task_id].setdefault(
                    "container_id", hashlib.sha256(claim.allocation_id.encode()).hexdigest(),
                )
            if fault == "hang_after_start":
                try:
                    await asyncio.sleep(3600)
                finally:
                    # Models a Broker restart: an interrupted running operation becomes uncertain.
                    record["state"] = "uncertain"
        except (BrokerError, DistributedError) as exc:
            raise BrokerTransportRejected(exc.code, exc.status_code) from exc
        effects = {"started": False}

        def mark() -> None:
            effects["started"] = True

        try:
            if fault == "crash_after_start":
                mark()
                record["state"] = "uncertain"
                raise ConnectionResetError("broker connection lost")
            if self.hook is not None:
                self.hook(kind)
            result = await self._execute(claim, signature, request, kind, arguments, mark)
            result = self.result_override.get(kind, result)
            if fault == "error_after_effect":
                mark()
                raise BrokerError("runtime_operation_failed", "after effect", 502)
        except BrokerError as exc:
            record["state"] = "uncertain" if effects["started"] else "failed_before_effects"
            await _call(
                self.authority.record_operation_state,
                claim, signature, "uncertain" if effects["started"] else "failed", outcome={"code": exc.code},
            )
            raise BrokerTransportRejected(exc.code, exc.status_code) from exc
        except BaseException:
            record["state"] = "uncertain"
            raise
        envelope = {
            "schema_version": 1, "claim_id": claim.claim_id, "operation_id": claim.operation_id,
            "task_id": claim.task_id, "project_id": claim.project_id, "snapshot_id": claim.snapshot_id,
            "snapshot_digest": claim.snapshot_digest, "allocation_id": claim.allocation_id,
            "lease_generation": claim.lease_generation, "status": "completed", "result": result,
        }
        try:
            await _call(self.authority.validate_and_record_result, claim, signature, envelope)
        except (BrokerError, DistributedError) as exc:
            record["state"] = "uncertain"
            await _call(
                self.authority.record_operation_state, claim, signature, "uncertain", outcome={"code": exc.code},
            )
            raise BrokerTransportRejected(exc.code, exc.status_code) from exc
        record["state"] = "completed"
        self.log.append((claim.task_id, kind))
        if fault == "drop_reply":
            raise ConnectionResetError("reply lost")
        reply = {
            "schema_version": 1, "operation_id": claim.operation_id, "task_id": claim.task_id,
            "status": "completed", "result": result,
        }
        if fault == "tamper_result":
            reply["result"] = {**result, "tampered": True}
        elif fault == "wrong_identity":
            reply["operation_id"] = "0" * 32
        elif fault == "oversized":
            reply["result"] = {**result, "padding": "x" * (9 * 1024 * 1024)}
        elif fault == "malformed":
            reply = {"status": "completed"}
        return reply

    async def reconcile(self, request: dict[str, Any], signature: str) -> tuple[dict[str, Any], str]:
        """Mirror ``BrokerService.reconcile``: verify, consume once, fence, then inspect or remove.

        ``reconcile_fault`` injects transport and runtime outcomes; it never creates a real container.
        """
        self.reconcile_requests.append((request, signature))
        fault = self.reconcile_fault
        if fault == "unavailable":
            raise BrokerTransportUnavailable("broker_unreachable")
        if fault == "hang":
            await asyncio.sleep(3600)
        try:
            parsed = ReconciliationRequest.from_dict(request)
            verify_reconciliation_request(parsed, signature, self.authority.public_key, int(self.clock()))
            if parsed.request_id in self.seen_reconciliations:
                raise BrokerError("request_replayed", "replay", 409)
            self.seen_reconciliations.add(parsed.request_id)
            operations = self.operations.get(parsed.task_id, {})
            if any(item["state"] in {"claimed", "running"} for item in operations.values()):
                raise BrokerError("operation_active", "active", 409)
            task = self.tasks.get(parsed.task_id)
            if task is not None and parsed.lease_generation <= self.fences.get(parsed.task_id, 0):
                raise BrokerError("stale_fence", "stale", 409)
        except BrokerError as exc:
            raise BrokerTransportRejected(exc.code, exc.status_code) from exc
        container_id = None
        if task is None or task["allocation_id"] != parsed.allocation_id:
            observed, outcome, ownership, error = "ownership_mismatch", "refused", False, (
                "task_unknown" if task is None else "allocation_binding_mismatch"
            )
            task_state, slot_state, fence = None if task is None else task["state"], None, None
        else:
            self.fences[parsed.task_id] = parsed.lease_generation
            fence = reconciliation_fence(parsed.request_id)
            container_id = task.get("container_id")
            error = None
            if any(item["state"] == "uncertain" for item in operations.values()):
                outcome = "not_requested" if parsed.mode == "inspect" else "refused"
                observed = "inspection_inconclusive" if parsed.mode == "inspect" else "cleanup_uncertain"
                ownership, error, slot_state = False, "worker_custody_unresolved", "quarantined"
            elif parsed.mode == "inspect":
                outcome = "not_requested"
                observed = "verified_running" if task["container"] else "verified_absent"
                if fault in {"inconclusive", "runtime_unavailable"}:
                    observed = "inspection_inconclusive" if fault == "inconclusive" else "runtime_unavailable"
                    error = "container_state_unavailable"
                ownership = observed.startswith("verified")
                slot_state = "released" if task["state"] == "removed" else "quarantined"
            elif fault in {"remove_fails", "stop_only", "inconclusive", "runtime_unavailable", "cleanup_exception"}:
                observed = {
                    "remove_fails": "cleanup_uncertain", "stop_only": "verified_stopped_allocated",
                    "inconclusive": "inspection_inconclusive", "runtime_unavailable": "runtime_unavailable",
                    "cleanup_exception": "cleanup_uncertain",
                }[fault]
                outcome = "failed"
                ownership = fault == "stop_only"
                error = "container_still_present" if fault != "stop_only" else None
                if task["container"] and fault == "stop_only":
                    task["state"] = "uncertain"
                slot_state = "quarantined"
            else:
                outcome = "removed" if container_id is not None else "never_created"
                observed, ownership = "verified_absent", True
                task["container"] = False
                task["state"] = "removed"
                slot_state = "released"
            task_state = task["state"]
        evidence = {
            "schema_version": 1, "evidence_id": hashlib.sha256(parsed.request_id.encode()).hexdigest()[:32],
            "request_id": parsed.request_id, "mode": parsed.mode, "task_id": parsed.task_id,
            "allocation_id": parsed.allocation_id, "container_id": container_id,
            "ownership_verified": ownership, "snapshot_digest": parsed.snapshot_digest,
            "image_digest": parsed.image_digest, "resource_profile": parsed.resource_profile,
            "broker_identity": self.identity, "lease_generation": parsed.lease_generation,
            "fencing_token_hash": fence,
            "operations": [dict(item) for item in operations.values()],
            "task_state": task_state, "slot_state": slot_state, "observed_state": observed,
            "cleanup_outcome": outcome, "error_code": error, "observed_at": int(self.clock()),
        }
        sealed = seal_evidence(evidence)
        if self.evidence_override is not None:
            sealed = self.evidence_override(sealed)
        if fault == "drop":
            raise BrokerTransportInterrupted("broker_connection_lost")
        return {"schema_version": 1, "evidence": sealed}, self.identity

    async def _execute(
        self, claim: TaskClaim, signature: str, request: dict[str, Any], kind: str,
        arguments: dict[str, Any], mark: Callable[[], None],
    ) -> dict[str, Any]:
        task = self.tasks.get(claim.task_id)
        if kind == "prepare":
            if task is not None:
                raise BrokerError("task_state_invalid", "already prepared", 409)
            mark()
            manifest, files = await _call(
                self.authority.fetch_exact_snapshot, claim, signature, request["snapshot_grant"],
            )
            self.tasks[claim.task_id] = {
                "state": "ready", "original": dict(files), "files": dict(files), "container": False,
                "allocation_id": claim.allocation_id,
            }
            return {
                "state": "ready", "snapshot_id": claim.snapshot_id,
                "snapshot_digest": claim.snapshot_digest, "workspace_prepared": True,
            }
        if task is None:
            raise BrokerError("task_unknown", "unknown", 404)
        if kind == "start":
            if task["state"] != "ready":
                raise BrokerError("task_state_invalid", "state", 409)
            mark()
            task["container"] = True
            task["state"] = "running"
            return {"state": "running", "allocation_id": claim.allocation_id}
        if kind in {"read_file", "list_files", "write_file", "patch_file", "delete_file"}:
            if task["state"] not in {"ready", "running"}:
                raise BrokerError("task_state_invalid", "state", 409)
            return {**self._file(task["files"], kind, arguments, mark), "duration_seconds": 0, "exit_status": 0}
        if kind == "verify":
            if task["state"] != "running":
                raise BrokerError("task_state_invalid", "state", 409)
            mark()
            status, stdout, stderr = self.verifier(dict(task["files"]), list(arguments["argv"]))
            return {
                "exit_status": status, "stdout": stdout, "stderr": stderr, "duration_seconds": 0.01,
                "timed_out": status == -9, "resource_limit_failure": False,
                "operation_id": claim.operation_id, "input_snapshot_digest": claim.snapshot_digest,
            }
        if kind == "complete":
            if task["state"] != "running":
                raise BrokerError("task_state_invalid", "state", 409)
            mark()
            task["state"] = "completed"
            return {"state": "completed", "termination_evidence": "terminated:" + claim.allocation_id}
        if kind == "collect":
            if task["state"] != "completed":
                raise BrokerError("artifact_termination_unverified", "state", 409)
            changes = []
            original, current = task["original"], task["files"]
            for path in sorted(set(original) | set(current)):
                before, after = original.get(path), current.get(path)
                if before == after:
                    continue
                entry: dict[str, Any] = {
                    "path": path,
                    "preimage_sha256": None if before is None else hashlib.sha256(before).hexdigest(),
                    "postimage_sha256": None if after is None else hashlib.sha256(after).hexdigest(),
                    "size_bytes": 0 if after is None else len(after),
                }
                if after is not None:
                    entry["artifact_base64"] = base64.b64encode(after).decode("ascii")
                changes.append(entry)
            return {
                "input_snapshot_digest": claim.snapshot_digest,
                "provenance": {"snapshot_id": claim.snapshot_id, "snapshot_digest": claim.snapshot_digest},
                "changed_files": changes,
                "artifact_manifest_sha256": hashlib.sha256(canonical_json(changes)).hexdigest(),
                "collection_complete": True,
            }
        if kind in {"remove", "cancel", "terminate"}:
            if task["state"] == "removed" and kind == "remove":
                return {"state": "removed", "idempotent": True}
            mark()
            if kind != "remove":
                task["state"] = "cleaning_up"
                return {"state": "cleaning_up", "termination_evidence": "terminated"}
            had_container = task["container"]
            task["state"] = "removed"
            task["container"] = False
            if not had_container:
                return {"state": "removed", "cancelled_before_start": True}
            return {"state": "removed", "termination_evidence": "terminated", "cleanup_evidence": "removed"}
        if kind == "status":
            return {"state": task["state"], "container_state": None, "snapshot_digest": claim.snapshot_digest}
        raise BrokerError("tool_not_allowed", "kind", 403)

    @staticmethod
    def _file(files: dict[str, bytes], kind: str, arguments: dict[str, Any], mark: Callable[[], None]) -> dict[str, Any]:
        path = arguments["path"]
        if kind == "list_files":
            prefix = "" if path == "." else path + "/"
            entries = sorted({name[len(prefix):].split("/", 1)[0] for name in files if name.startswith(prefix)})
            return {"entries": entries}
        existing = files.get(path)
        if kind == "read_file":
            if existing is None:
                raise BrokerError("file_not_found", "missing", 404)
            return {"content": existing.decode("utf-8"), "sha256": hashlib.sha256(existing).hexdigest()}
        expected = arguments["expected_sha256"]
        if kind == "write_file":
            if (existing is None) != (expected is None) or (
                existing is not None and hashlib.sha256(existing).hexdigest() != expected
            ):
                raise BrokerError("preimage_conflict", "preimage", 409)
            mark()
            data = arguments["content"].encode("utf-8")
            files[path] = data
            return {
                "written": True, "preimage_sha256": expected, "postimage_sha256": hashlib.sha256(data).hexdigest(),
            }
        if existing is None or hashlib.sha256(existing).hexdigest() != expected:
            raise BrokerError("preimage_conflict", "preimage", 409)
        if kind == "delete_file":
            mark()
            del files[path]
            return {"deleted": True, "preimage_sha256": expected}
        text = existing.decode("utf-8")
        if text.count(arguments["old"]) != 1:
            raise BrokerError("patch_conflict", "patch", 409)
        mark()
        data = text.replace(arguments["old"], arguments["new"], 1).encode("utf-8")
        files[path] = data
        return {"written": True, "preimage_sha256": expected, "postimage_sha256": hashlib.sha256(data).hexdigest()}

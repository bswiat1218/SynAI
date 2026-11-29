"""Core-to-Broker execution adapter for production SUPERVISED tasks (Phase 13F-B).

Core never receives a container-runtime socket and never executes model output on the
Core host.  Each approved operation is journaled, claimed with a short-lived signed
claim, dispatched over a restricted transport and accepted only after its result is
verified against the durable Broker result record and a kind-specific schema.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import secrets
from typing import Any, Protocol

from synai.broker.operations import validate_operation
from synai.broker.protocol import BrokerError, canonical_json
from synai.broker.snapshots import validate_relative_path
from synai.web.broker_authority import CoreBrokerAuthority, IssuedBrokerClaim
from synai.web.distributed import DistributedError
from synai.web.task_authority import (
    MUTATION_KINDS,
    PRODUCTION_BROKER_KINDS,
    ProductionTaskAuthority,
    TaskOwner,
)

MAX_REPLY_BYTES = 8 * 1024 * 1024
DEFAULT_OPERATION_TIMEOUT = 60.0
_HASH_LENGTH = 64


class BrokerAdapterError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BrokerRefused(BrokerAdapterError):
    """The operation provably did not produce Broker side effects."""


class BrokerUnavailable(BrokerRefused):
    """The Broker was unreachable before a request could leave Core."""


class BrokerOutcomeUnknown(BrokerAdapterError):
    """The Broker may have acted; the operation must never be replayed automatically."""


class BrokerIntegrityError(BrokerOutcomeUnknown):
    """The Broker reply was malformed, oversized or did not match durable provenance."""


class UnsupportedOperation(BrokerAdapterError):
    """The requested tool cannot be represented in the restricted Broker protocol."""


class BrokerTransportRejected(Exception):
    """Raised by a transport when the Broker returned an explicit error reply."""

    def __init__(self, code: str, status: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class BrokerTransportUnavailable(Exception):
    """Raised by a transport when no request bytes were sent to the Broker."""


class BrokerTransportInterrupted(Exception):
    """Raised by a transport when the request may have reached the Broker but no valid reply arrived."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BrokerTransport(Protocol):
    async def submit(self, request: dict[str, Any]) -> dict[str, Any]: ...


class DisabledBrokerTransport:
    """Production transport placeholder while the real Broker host is unqualified."""

    async def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        raise BrokerTransportUnavailable("production_broker_not_qualified")

    async def reconcile(self, request: dict[str, Any], signature: str) -> tuple[dict[str, Any], str]:
        raise BrokerTransportUnavailable("production_broker_not_qualified")


class BrokerExecutionAdapter:
    """Translate journaled, approved operations into restricted versioned Broker requests."""

    def __init__(
        self,
        tasks: ProductionTaskAuthority,
        authority: CoreBrokerAuthority,
        transport: BrokerTransport,
        *,
        operation_timeout: float = DEFAULT_OPERATION_TIMEOUT,
    ) -> None:
        if authority.production_authority is not tasks:
            raise ValueError("Broker authority must be bound to the production task authority")
        if not 0 < operation_timeout <= 600:
            raise ValueError("operation timeout is invalid")
        # A transport that classifies its own pre-dispatch failures must finish doing so before
        # the adapter's overall timeout, which conservatively treats every expiry as uncertain.
        pre_dispatch = getattr(transport, "pre_dispatch_timeout", None)
        if pre_dispatch is not None and not 0 < pre_dispatch < operation_timeout:
            raise ValueError("transport pre-dispatch budget must be shorter than the operation timeout")
        self.tasks = tasks
        self.authority = authority
        self.transport = transport
        self.operation_timeout = operation_timeout

    async def execute(
        self,
        owner: TaskOwner,
        kind: str,
        arguments: dict[str, Any],
        *,
        step_id: str | None = None,
    ) -> dict[str, Any]:
        if kind not in PRODUCTION_BROKER_KINDS:
            raise UnsupportedOperation("operation_unsupported", "Operation is not representable in the Broker protocol.")
        try:
            validated = validate_operation(kind, arguments)
        except BrokerError as exc:
            raise BrokerRefused("operation_invalid", exc.public_message) from exc
        operation_id = secrets.token_hex(16)
        try:
            self.tasks.begin_operation(owner, operation_id, kind, validated, step_id=step_id)
        except DistributedError as exc:
            raise BrokerRefused(exc.code, exc.public_message) from exc
        try:
            issued = self.authority.issue_claim(owner.task_id, operation_id, kind, validated)
        except (DistributedError, BrokerError) as exc:
            self._record_local(owner, operation_id, "refused", _code(exc))
            raise BrokerRefused(_code(exc), "Core refused to issue a Broker claim.") from exc
        try:
            self.tasks.mark_operation(owner, operation_id, "dispatched")
        except DistributedError as exc:
            # Nothing was sent; the short-lived claim expires and restart recovery fails it.
            raise BrokerRefused(exc.code, "Task ownership changed before dispatch.") from exc
        request = {
            "schema_version": 1,
            "claim": issued.claim.to_dict(),
            "claim_signature": issued.signature,
            "kind": kind,
            "arguments": validated,
        }
        if issued.snapshot_grant is not None:
            request["snapshot_grant"] = issued.snapshot_grant
        try:
            reply = await asyncio.wait_for(self.transport.submit(request), timeout=self.operation_timeout)
        except asyncio.CancelledError:
            self._uncertain(owner, operation_id, issued, "operation_cancelled_in_flight")
            raise
        except TimeoutError as exc:
            self._uncertain(owner, operation_id, issued, "operation_timeout")
            raise BrokerOutcomeUnknown("operation_timeout", "Broker operation outcome is unknown after timeout.") from exc
        except BrokerTransportUnavailable as exc:
            return self._refused_before_send(owner, operation_id, issued, exc)
        except BrokerTransportRejected as exc:
            return self._rejected(owner, operation_id, issued, exc)
        except BrokerTransportInterrupted as exc:
            code = _bounded_code(exc.code)
            if code == "broker_refused" or code.startswith("broker_result_"):
                code = "broker_communication_interrupted"
            self._uncertain(owner, operation_id, issued, code)
            raise BrokerOutcomeUnknown(code, "Broker communication failed after dispatch.") from exc
        except Exception as exc:
            self._uncertain(owner, operation_id, issued, "broker_communication_interrupted")
            raise BrokerOutcomeUnknown(
                "broker_communication_interrupted", "Broker communication failed after dispatch.",
            ) from exc
        try:
            result = self._validate_reply(issued, kind, validated, reply)
        except BrokerIntegrityError:
            self._uncertain(owner, operation_id, issued, "broker_result_invalid")
            raise
        digest = hashlib.sha256(canonical_json(result)).hexdigest()
        try:
            self.tasks.mark_operation(owner, operation_id, "completed", result_digest=digest)
        except DistributedError as exc:
            raise BrokerOutcomeUnknown(exc.code, "Validated result could not be recorded under current ownership.") from exc
        return result

    # -- outcome classification --------------------------------------------------------

    def _refused_before_send(
        self, owner: TaskOwner, operation_id: str, issued: IssuedBrokerClaim, exc: Exception,
    ) -> dict[str, Any]:
        code = str(exc) if str(exc) else "broker_unavailable"
        self._fail_claim(issued, code)
        if self._claim_state(issued) != "failed":
            self._uncertain(owner, operation_id, issued, "broker_outcome_uncertain")
            raise BrokerOutcomeUnknown("broker_outcome_uncertain", "Broker claim advanced unexpectedly.") from exc
        self._record_local(owner, operation_id, "failed", "broker_unavailable")
        raise BrokerUnavailable(code, "Broker is unavailable; no request was sent.") from exc

    def _rejected(
        self, owner: TaskOwner, operation_id: str, issued: IssuedBrokerClaim, exc: BrokerTransportRejected,
    ) -> dict[str, Any]:
        code = exc.code if isinstance(exc.code, str) and exc.code else "broker_rejected"
        if issued.claim.tool_kind == "prepare":
            self._uncertain(owner, operation_id, issued, "broker_prepare_allocation_unknown")
            raise BrokerOutcomeUnknown(
                "broker_prepare_allocation_unknown", "Broker may have allocated a slot before refusing preparation.",
            ) from exc
        state = self._claim_state(issued)
        if state == "issued":
            # The Broker replied with an error before marking the operation running.
            self._fail_claim(issued, code)
            state = self._claim_state(issued)
        if state == "failed":
            self._record_local(owner, operation_id, "failed", _bounded_code(code))
            raise BrokerRefused(_bounded_code(code), "Broker refused the operation before side effects.") from exc
        self._uncertain(owner, operation_id, issued, "broker_outcome_uncertain")
        raise BrokerOutcomeUnknown(_bounded_code(code), "Broker refused after the operation may have started.") from exc

    def _uncertain(self, owner: TaskOwner, operation_id: str, issued: IssuedBrokerClaim, code: str) -> None:
        try:
            self.authority.record_operation_state(issued.claim, issued.signature, "uncertain", outcome={"code": code})
        except (DistributedError, BrokerError):
            pass
        self._record_local(owner, operation_id, "uncertain", code)

    def _fail_claim(self, issued: IssuedBrokerClaim, code: str) -> None:
        # Only an ``issued`` claim may be failed locally: a concurrent Broker running mark must
        # survive so that the outcome is classified uncertain rather than refused.
        try:
            self.authority.record_operation_state(
                issued.claim, issued.signature, "failed", outcome={"code": _bounded_code(code)},
                expected_states=("issued",),
            )
        except (DistributedError, BrokerError):
            pass

    def _record_local(self, owner: TaskOwner, operation_id: str, state: str, code: str) -> None:
        try:
            self.tasks.mark_operation(owner, operation_id, state, error_code=_bounded_code(code))
        except DistributedError:
            # Ownership was lost; restart recovery classifies unresolved operations conservatively.
            pass

    def _claim_state(self, issued: IssuedBrokerClaim) -> str | None:
        with self.authority.database.connect() as connection:
            row = connection.execute(
                "SELECT state FROM broker_claims WHERE claim_id = ? AND operation_id = ?",
                (issued.claim.claim_id, issued.claim.operation_id),
            ).fetchone()
        return None if row is None else row["state"]

    # -- result verification -----------------------------------------------------------

    def _validate_reply(
        self, issued: IssuedBrokerClaim, kind: str, arguments: dict[str, Any], reply: object,
    ) -> dict[str, Any]:
        claim = issued.claim
        try:
            encoded = canonical_json(reply)
        except BrokerError as exc:
            raise BrokerIntegrityError("broker_result_invalid", "Broker reply is not canonical JSON.") from exc
        if len(encoded) > MAX_REPLY_BYTES:
            raise BrokerIntegrityError("broker_result_oversized", "Broker reply exceeds its bound.")
        if (
            not isinstance(reply, dict)
            or set(reply) != {"schema_version", "operation_id", "task_id", "status", "result"}
            or reply["schema_version"] != 1 or reply["status"] != "completed"
            or reply["operation_id"] != claim.operation_id or reply["task_id"] != claim.task_id
            or not isinstance(reply["result"], dict)
        ):
            raise BrokerIntegrityError("broker_result_mismatch", "Broker reply identity does not match the claim.")
        with self.authority.database.connect() as connection:
            stored = connection.execute(
                "SELECT r.claim_id, r.result_json, r.result_digest, c.state FROM broker_task_results r "
                "JOIN broker_claims c ON c.claim_id = r.claim_id "
                "WHERE r.operation_id = ? AND r.task_id = ?",
                (claim.operation_id, claim.task_id),
            ).fetchone()
        if stored is None or stored["claim_id"] != claim.claim_id or stored["state"] != "completed":
            raise BrokerIntegrityError("broker_result_unrecorded", "Broker result lacks durable Core provenance.")
        if not hmac.compare_digest(
            hashlib.sha256(stored["result_json"].encode("utf-8")).hexdigest(), stored["result_digest"],
        ):
            raise BrokerIntegrityError("broker_result_unrecorded", "Durable Broker result digest is invalid.")
        envelope = json.loads(stored["result_json"])
        if canonical_json(envelope.get("result")) != canonical_json(reply["result"]):
            raise BrokerIntegrityError("broker_result_mismatch", "Broker reply differs from its durable result.")
        result = reply["result"]
        try:
            _validate_result_schema(claim, kind, arguments, result)
        except (KeyError, TypeError, ValueError, BrokerError) as exc:
            raise BrokerIntegrityError("broker_result_invalid", "Broker result does not match its schema.") from exc
        return result


def _code(exc: Exception) -> str:
    return _bounded_code(getattr(exc, "code", "broker_refused"))


def _bounded_code(code: object) -> str:
    text = str(code)[:64]
    return text if text and text.replace("_", "a").isalnum() and text[0].isalpha() and text.islower() else "broker_refused"


def _is_hash(value: object) -> bool:
    return isinstance(value, str) and len(value) == _HASH_LENGTH and all(c in "0123456789abcdef" for c in value)


def _is_duration(value: object) -> bool:
    return type(value) in {int, float} and math.isfinite(value) and 0 <= value <= 3600


def _exact(result: dict[str, Any], required: set[str], optional: set[str] = frozenset()) -> None:
    keys = set(result)
    if not required.issubset(keys) or keys - required - optional:
        raise ValueError("result keys are invalid")


def _validate_result_schema(claim: Any, kind: str, arguments: dict[str, Any], result: dict[str, Any]) -> None:
    timing = {"duration_seconds", "exit_status"}
    if kind == "prepare":
        _exact(result, {"state", "snapshot_id", "snapshot_digest", "workspace_prepared"})
        if (
            result["state"] != "ready" or result["snapshot_id"] != claim.snapshot_id
            or result["snapshot_digest"] != claim.snapshot_digest or result["workspace_prepared"] is not True
        ):
            raise ValueError("prepare result mismatch")
    elif kind == "start":
        _exact(result, {"state", "allocation_id"})
        if result["state"] != "running" or result["allocation_id"] != claim.allocation_id:
            raise ValueError("start result mismatch")
    elif kind == "status":
        _exact(result, {"state", "container_state", "snapshot_digest"})
        if result["snapshot_digest"] != claim.snapshot_digest or not isinstance(result["state"], str):
            raise ValueError("status result mismatch")
    elif kind == "read_file":
        _exact(result, {"content", "sha256"} | timing)
        content = result["content"]
        if (
            not isinstance(content, str)
            or hashlib.sha256(content.encode("utf-8")).hexdigest() != result["sha256"]
            or result["exit_status"] != 0
        ):
            raise ValueError("read result mismatch")
    elif kind == "list_files":
        _exact(result, {"entries"} | timing)
        entries = result["entries"]
        if (
            not isinstance(entries, list) or len(entries) > 4096
            or any(not isinstance(item, str) or not item or "/" in item or item in {".", ".."} for item in entries)
            or entries != sorted(set(entries)) or result["exit_status"] != 0
        ):
            raise ValueError("list result mismatch")
    elif kind in {"write_file", "patch_file"}:
        _exact(result, {"written", "preimage_sha256", "postimage_sha256"} | timing)
        if (
            result["written"] is not True or result["preimage_sha256"] != arguments["expected_sha256"]
            or not _is_hash(result["postimage_sha256"]) or result["exit_status"] != 0
        ):
            raise ValueError("write result mismatch")
        if kind == "write_file" and result["postimage_sha256"] != hashlib.sha256(
            arguments["content"].encode("utf-8"),
        ).hexdigest():
            raise ValueError("write postimage mismatch")
    elif kind == "delete_file":
        _exact(result, {"deleted", "preimage_sha256"} | timing)
        if result["deleted"] is not True or result["preimage_sha256"] != arguments["expected_sha256"]:
            raise ValueError("delete result mismatch")
    elif kind == "verify":
        _exact(result, {
            "exit_status", "stdout", "stderr", "duration_seconds", "timed_out",
            "resource_limit_failure", "operation_id", "input_snapshot_digest",
        })
        if (
            type(result["exit_status"]) is not int or not isinstance(result["stdout"], str)
            or not isinstance(result["stderr"], str) or not _is_duration(result["duration_seconds"])
            or type(result["timed_out"]) is not bool or type(result["resource_limit_failure"]) is not bool
            or result["operation_id"] != claim.operation_id
            or result["input_snapshot_digest"] != claim.snapshot_digest
        ):
            raise ValueError("verify result mismatch")
    elif kind == "complete":
        _exact(result, {"state", "termination_evidence"})
        if result["state"] != "completed" or not result["termination_evidence"]:
            raise ValueError("complete result mismatch")
    elif kind == "collect":
        _exact(result, {
            "input_snapshot_digest", "provenance", "changed_files",
            "artifact_manifest_sha256", "collection_complete",
        })
        if (
            result["input_snapshot_digest"] != claim.snapshot_digest
            or result["collection_complete"] is not True or not isinstance(result["provenance"], dict)
            or result["artifact_manifest_sha256"] != hashlib.sha256(canonical_json(result["changed_files"])).hexdigest()
        ):
            raise ValueError("collect result mismatch")
        changes = result["changed_files"]
        if not isinstance(changes, list) or len(changes) > 512:
            raise ValueError("collect changes invalid")
        seen: set[str] = set()
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("collect change invalid")
            postimage = change.get("postimage_sha256")
            _exact(change, {"path", "preimage_sha256", "postimage_sha256", "size_bytes"} | (
                {"artifact_base64"} if postimage is not None else set()
            ))
            path = validate_relative_path(change["path"])
            if (
                path in seen
                or (change["preimage_sha256"] is not None and not _is_hash(change["preimage_sha256"]))
                or (postimage is not None and not _is_hash(postimage))
                or (change["preimage_sha256"] is None and postimage is None)
                or type(change["size_bytes"]) is not int or change["size_bytes"] < 0
                or (postimage is not None and not isinstance(change["artifact_base64"], str))
            ):
                raise ValueError("collect change invalid")
            seen.add(path)
    elif kind == "remove":
        if result.get("state") != "removed":
            raise ValueError("remove result mismatch")
        if result.get("idempotent") is True:
            _exact(result, {"state", "idempotent"})
        elif result.get("cancelled_before_start") is True:
            _exact(result, {"state", "cancelled_before_start"})
        else:
            _exact(result, {"state", "termination_evidence", "cleanup_evidence"})
            if not result["termination_evidence"] or not result["cleanup_evidence"]:
                raise ValueError("remove evidence missing")
    elif kind in {"cancel", "terminate"}:
        if kind == "cancel" and result.get("cancelled_before_start") is True:
            _exact(result, {"state", "cancelled_before_start"})
            if result["state"] != "removed":
                raise ValueError("cancel result mismatch")
        else:
            _exact(result, {"state", "termination_evidence"})
            if result["state"] != "cleaning_up":
                raise ValueError("cancel result mismatch")
    else:
        raise ValueError("unsupported kind")


# -- agent tool translation -----------------------------------------------------------

SUPPORTED_AGENT_TOOLS = frozenset({"list_files", "read_file", "write_file", "patch_file", "delete_file"})
# Tools that exist in the local agent but have no safe restricted Broker representation.
UNSUPPORTED_AGENT_TOOLS = {
    "terminal": "Model-generated commands are never executed; only approved verification checks run.",
    "fetch_url": "Broker task containers have no network egress.",
}


class BrokerToolAdapter:
    """Translate the existing agent tool surface into scoped Broker file operations.

    Paths are Broker-workspace-relative manifest paths, never Core filesystem paths.
    Expected preimages are tracked from the immutable manifest and accepted postimages.
    """

    def __init__(
        self,
        adapter: BrokerExecutionAdapter,
        owner: TaskOwner,
        manifest_hashes: dict[str, str],
    ) -> None:
        self.adapter = adapter
        self.owner = owner
        self.manifest = dict(manifest_hashes)
        self.known: dict[str, str | None] = dict(manifest_hashes)
        self.touched: dict[str, str] = {}
        self.originals: dict[str, str] = {}

    async def call(self, name: str, arguments: object, *, step_id: str | None = None) -> dict[str, Any]:
        if name in UNSUPPORTED_AGENT_TOOLS:
            raise UnsupportedOperation("tool_unsupported", UNSUPPORTED_AGENT_TOOLS[name])
        if name not in SUPPORTED_AGENT_TOOLS or not isinstance(arguments, dict):
            raise UnsupportedOperation("tool_unsupported", "Tool is not representable in the Broker protocol.")
        try:
            raw = arguments.get("path", ".")
            path = "." if name == "list_files" and raw == "." else validate_relative_path(raw)
        except (BrokerError, TypeError) as exc:
            raise BrokerRefused("operation_invalid", "Tool path is invalid.") from exc
        if name == "list_files":
            return await self.adapter.execute(self.owner, "list_files", {"path": path}, step_id=step_id)
        if name == "read_file":
            result = await self.adapter.execute(self.owner, "read_file", {"path": path}, step_id=step_id)
            self.known[path] = result["sha256"]
            if path not in self.touched and self.manifest.get(path) == result["sha256"]:
                self.originals[path] = result["content"]
            return result
        expected = self.known.get(path)
        if name == "write_file":
            payload = {"path": path, "content": arguments.get("content"), "expected_sha256": expected}
        elif name == "patch_file":
            payload = {
                "path": path, "old": arguments.get("old"), "new": arguments.get("new"),
                "expected_sha256": expected,
            }
        else:
            payload = {"path": path, "expected_sha256": expected}
        if name in {"patch_file", "delete_file"} and expected is None:
            raise BrokerRefused("operation_target_missing", "Target does not exist in the task workspace.")
        result = await self.adapter.execute(self.owner, name, payload, step_id=step_id)
        if name == "delete_file":
            self.known[path] = None
            self.touched[path] = "delete"
        else:
            self.known[path] = result["postimage_sha256"]
            self.touched[path] = "write"
        return result


assert {"write_file", "patch_file", "delete_file"} == set(MUTATION_KINDS)

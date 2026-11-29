"""Phase 13F-D exact-allocation reconciliation contract.

Core signs a single-use, short-lived :class:`ReconciliationRequest` bound to one task, one Broker
allocation, its immutable digests and a new, strictly greater fencing generation. The Broker answers
with bounded, digest-sealed evidence describing what it observed for *exactly* that recorded
allocation. Core recomputes every safety conclusion itself; no Broker-supplied boolean, bare runtime
error or missing row is ever accepted as proof that an allocation is gone.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from dataclasses import asdict, dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from synai.broker.protocol import BrokerError, canonical_json


SCHEMA_VERSION = 1
REQUEST_DOMAIN = b"synai-broker-reconciliation-request-v1\n"
EVIDENCE_DOMAIN = b"synai-broker-reconciliation-evidence-v1\n"
MAX_REQUEST_LIFETIME_SECONDS = 120
MAX_EVIDENCE_AGE_SECONDS = 120
MAX_CLOCK_SKEW_SECONDS = 5
MAX_OPERATIONS = 512
MAX_EVIDENCE_BYTES = 128 * 1024
MODES = frozenset({"inspect", "remove"})

# What the Broker observed for the exact recorded allocation.
OBSERVED_STATES = frozenset({
    "verified_running",            # exact owned container exists and is running
    "verified_stopped_allocated",  # exact owned container exists, stopped, still allocated
    "verified_absent",             # exact recorded container ID is proven absent by the runtime
    "inspection_inconclusive",     # runtime answered but ownership/state could not be established
    "runtime_unavailable",         # runtime could not be queried at all
    "ownership_mismatch",          # durable record or runtime identity differs from the request
    "cleanup_uncertain",           # removal was attempted but its outcome is not proven
})
CLEANUP_OUTCOMES = frozenset({
    "not_requested",   # inspect mode: no side effects were attempted
    "removed",         # exact owned container removed and absence re-verified
    "never_created",   # write-ahead ledger proves no container was ever reserved
    "refused",         # Broker refused to attempt cleanup (ownership or state not trusted)
    "failed",          # cleanup was attempted and did not complete
})
SLOT_STATES = frozenset({"allocated", "release_pending", "quarantined", "released"})
BROKER_TASK_STATES = frozenset({
    "preparing", "ready", "running", "cancelling", "completed", "failed",
    "interrupted", "uncertain", "cleaning_up", "removed",
})
BROKER_OPERATION_STATES = frozenset({
    "claimed", "running", "completed", "failed_before_effects", "uncertain", "reconciled",
})
# An operation in one of these states can never again produce side effects.
SETTLED_OPERATION_STATES = frozenset({"completed", "failed_before_effects", "reconciled"})
_ID = re.compile(r"[a-f0-9]{32}\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_PROFILE = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_KIND = re.compile(r"[a-z][a-z_]{0,31}\Z")
_CONTAINER = re.compile(r"[a-f0-9]{64}\Z")
_ISSUER = re.compile(r"synai-core:[a-f0-9]{32}\Z")

EVIDENCE_FIELDS = frozenset({
    "schema_version", "evidence_id", "request_id", "mode", "task_id", "allocation_id",
    "container_id", "ownership_verified", "snapshot_digest", "image_digest", "resource_profile",
    "broker_identity", "lease_generation", "fencing_token_hash", "operations", "task_state",
    "slot_state", "observed_state", "cleanup_outcome", "error_code", "observed_at",
    "evidence_digest",
})
_OPERATION_FIELDS = frozenset({"operation_id", "claim_id", "kind", "state"})


def _invalid(message: str) -> BrokerError:
    return BrokerError("reconciliation_request_invalid", message, 422)


@dataclass(frozen=True)
class ReconciliationRequest:
    schema_version: int
    request_id: str
    task_id: str
    allocation_id: str
    mode: str
    lease_generation: int
    snapshot_digest: str
    image_digest: str
    resource_profile: str
    issuer: str
    audience: str
    issued_at: int
    deadline: int

    def validate(self, now: int | None = None) -> None:
        timestamp = int(time.time()) if now is None else now
        for name in ("request_id", "task_id", "allocation_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not _ID.fullmatch(value):
                raise _invalid(f"Invalid {name}.")
        for name in ("snapshot_digest", "image_digest"):
            value = getattr(self, name)
            if not isinstance(value, str) or not _HASH.fullmatch(value):
                raise _invalid(f"Invalid {name}.")
        if (
            type(self.schema_version) is not int or self.schema_version != SCHEMA_VERSION
            or self.mode not in MODES
            or type(self.lease_generation) is not int or not 1 < self.lease_generation < 2**62
            or not isinstance(self.resource_profile, str) or not _PROFILE.fullmatch(self.resource_profile)
            or not isinstance(self.issuer, str) or not _ISSUER.fullmatch(self.issuer)
            or self.audience != f"synai-broker-reconcile:{self.allocation_id}"
            or type(self.issued_at) is not int or type(self.deadline) is not int
            or not 0 < self.deadline - self.issued_at <= MAX_REQUEST_LIFETIME_SECONDS
        ):
            raise _invalid("Reconciliation request fields are invalid.")
        if not self.issued_at - MAX_CLOCK_SKEW_SECONDS <= timestamp < self.deadline:
            raise BrokerError("reconciliation_request_expired", "Reconciliation request is not current.", 403)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: object) -> ReconciliationRequest:
        if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
            raise _invalid("Reconciliation request fields do not match protocol v1.")
        try:
            return cls(**value)
        except TypeError as exc:
            raise _invalid("Reconciliation request fields are invalid.") from exc

    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict())).hexdigest()


def sign_reconciliation_request(request: ReconciliationRequest, private_key: Ed25519PrivateKey) -> str:
    request.validate(request.issued_at)
    return private_key.sign(REQUEST_DOMAIN + canonical_json(request.to_dict())).hex()


def verify_reconciliation_request(
    request: ReconciliationRequest, signature: str, public_key: bytes, now: int | None = None,
) -> None:
    request.validate(now)
    if not isinstance(signature, str) or not re.fullmatch(r"[a-f0-9]{128}", signature):
        raise BrokerError("reconciliation_signature_invalid", "Reconciliation request signature is invalid.", 403)
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            bytes.fromhex(signature), REQUEST_DOMAIN + canonical_json(request.to_dict()),
        )
    except (InvalidSignature, ValueError) as exc:
        raise BrokerError(
            "reconciliation_signature_invalid", "Reconciliation request signature is invalid.", 403,
        ) from exc


RECONCILIATION_FENCE_PREFIX = "synai-reconciliation:"


def reconciliation_fence(request_id: str) -> str:
    """Fencing-token hash the Broker installs for one reconciliation; supersedes all prior claims.

    The preimage is public, so the registry refuses any claim whose token carries this prefix:
    no claim can ever satisfy a reconciliation fence.
    """
    return hashlib.sha256(f"{RECONCILIATION_FENCE_PREFIX}{request_id}".encode()).hexdigest()


def evidence_digest(evidence: dict[str, Any]) -> str:
    body = {key: value for key, value in evidence.items() if key != "evidence_digest"}
    return hashlib.sha256(EVIDENCE_DOMAIN + canonical_json(body)).hexdigest()


def seal_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    sealed = dict(evidence)
    sealed.pop("evidence_digest", None)
    sealed["evidence_digest"] = evidence_digest(sealed)
    validate_evidence_shape(sealed)
    return sealed


def validate_evidence_shape(evidence: object) -> dict[str, Any]:
    """Strict structural validation of Broker evidence. Proves nothing about safety on its own."""
    if not isinstance(evidence, dict) or set(evidence) != EVIDENCE_FIELDS:
        raise BrokerError("reconciliation_evidence_invalid", "Evidence fields do not match protocol v1.", 502)
    if len(canonical_json(evidence)) > MAX_EVIDENCE_BYTES:
        raise BrokerError("reconciliation_evidence_invalid", "Evidence exceeds its bound.", 502)
    checks = (
        evidence["schema_version"] == SCHEMA_VERSION and type(evidence["schema_version"]) is int,
        all(isinstance(evidence[name], str) and _ID.fullmatch(evidence[name])
            for name in ("evidence_id", "request_id", "task_id", "allocation_id")),
        all(isinstance(evidence[name], str) and _HASH.fullmatch(evidence[name])
            for name in ("snapshot_digest", "image_digest", "broker_identity", "evidence_digest")),
        evidence["fencing_token_hash"] is None
        or (isinstance(evidence["fencing_token_hash"], str) and _HASH.fullmatch(evidence["fencing_token_hash"])),
        evidence["mode"] in MODES,
        evidence["container_id"] is None
        or (isinstance(evidence["container_id"], str) and _CONTAINER.fullmatch(evidence["container_id"])),
        type(evidence["ownership_verified"]) is bool,
        isinstance(evidence["resource_profile"], str) and _PROFILE.fullmatch(evidence["resource_profile"]),
        type(evidence["lease_generation"]) is int and 1 < evidence["lease_generation"] < 2**62,
        evidence["task_state"] is None or evidence["task_state"] in BROKER_TASK_STATES,
        evidence["slot_state"] is None or evidence["slot_state"] in SLOT_STATES,
        evidence["observed_state"] in OBSERVED_STATES,
        evidence["cleanup_outcome"] in CLEANUP_OUTCOMES,
        evidence["error_code"] is None
        or (isinstance(evidence["error_code"], str) and _CODE.fullmatch(evidence["error_code"])),
        type(evidence["observed_at"]) is int and evidence["observed_at"] > 0,
        isinstance(evidence["operations"], list) and len(evidence["operations"]) <= MAX_OPERATIONS,
    )
    if not all(checks):
        raise BrokerError("reconciliation_evidence_invalid", "Evidence values are invalid.", 502)
    seen: set[str] = set()
    for item in evidence["operations"]:
        if (
            not isinstance(item, dict) or set(item) != _OPERATION_FIELDS
            or not isinstance(item["operation_id"], str) or not _ID.fullmatch(item["operation_id"])
            or not isinstance(item["claim_id"], str) or not _ID.fullmatch(item["claim_id"])
            or not isinstance(item["kind"], str) or not _KIND.fullmatch(item["kind"])
            or item["state"] not in BROKER_OPERATION_STATES
            or item["operation_id"] in seen
        ):
            raise BrokerError("reconciliation_evidence_invalid", "Evidence operation record is invalid.", 502)
        seen.add(item["operation_id"])
    if not hmac.compare_digest(evidence_digest(evidence), evidence["evidence_digest"]):
        raise BrokerError("reconciliation_evidence_invalid", "Evidence integrity digest does not match.", 502)
    return evidence


def proves_release(evidence: dict[str, Any]) -> bool:
    """Whether structurally valid evidence, on its own terms, proves the allocation is gone.

    Callers must separately bind the evidence to their own request and durable records.
    """
    return (
        evidence["mode"] == "remove"
        and evidence["ownership_verified"] is True
        and evidence["observed_state"] == "verified_absent"
        and evidence["cleanup_outcome"] in {"removed", "never_created"}
        and (evidence["cleanup_outcome"] == "never_created") == (evidence["container_id"] is None)
        and evidence["task_state"] == "removed"
        and evidence["slot_state"] == "released"
        and evidence["error_code"] is None
        and all(item["state"] in SETTLED_OPERATION_STATES for item in evidence["operations"])
    )

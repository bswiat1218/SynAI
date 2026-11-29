"""Protected registry-owner domain IPC (Phase 13F-A.5) -- NOT ACTIVATED.

The owner process runs the one pinned SQLite engine and the existing
``BrokerRegistry`` under a separate storage identity. The Broker reaches it only
through this bounded, authenticated, domain-specific protocol:

* Peer credentials are checked before any byte is read or written, and the
  Broker and owner identities must differ (a shared UID is not a boundary).
* A mutual HMAC handshake binds both ends to a provisioned 32-byte key; every
  frame then carries a direction/sequence-bound MAC.
* Frames are length-limited; messages have finite aggregate budgets and are
  chunked so complete historical collections are reassembled, never truncated.
* Only an allow-list of registry domain operations with typed, bounded
  arguments is dispatched. No SQL, connection, cursor or descriptor is exposed.
* Slot release is refused until physical cleanup is verified independently of
  the Broker peer; an authenticated peer's evidence string is not proof.
* All dispatch is serialized in the owner. A transport failure after a request
  was sent leaves the client latched as ``registry_owner_outcome_uncertain``;
  recovery requires a fresh, operator-accepted bootstrap (a new client).

Nothing in the Broker service, CLI or configuration constructs these classes.
Deterministic tests are not evidence of the OS identity, socket custody or
filesystem protection that must be independently provisioned and verified.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from types import SimpleNamespace
from typing import Any

from synai.broker.protocol import BrokerError, TaskClaim, canonical_json
from synai.broker.reconciliation import ReconciliationRequest
from synai.broker.registry import BrokerRegistry, RegistryTrust
from synai.broker.registry_vfs import PinnedDirfdVfs


MAGIC = b"SYNAI-REGOWN-1\n"
KEY_BYTES = 32
NONCE_BYTES = 32
MAC_BYTES = 32
MAX_FRAME_PAYLOAD = 256 * 1024
MAX_REQUEST_TOTAL = 8 * 1024 * 1024
MAX_RESPONSE_TOTAL = 64 * 1024 * 1024
MAX_IDENTIFIER = 128
MAX_MESSAGE = 512
_FRAME_FINAL = 0
_FRAME_MORE = 1
_HEADER = struct.Struct(">IB")
_CLIENT_TO_OWNER = b"c2o"
_OWNER_TO_CLIENT = b"o2c"

PeerCredentials = Callable[[socket.socket], tuple[int, int, int]]


class _ProtocolViolation(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def socket_peer_credentials(sock: socket.socket) -> tuple[int, int, int]:
    """Kernel-reported (pid, uid, gid) of the connected Unix-socket peer."""
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", data)


def _require_key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise BrokerError("registry_owner_key_invalid", "Registry-owner key is invalid.", 500)
    return key


def _recv_exact(sock: socket.socket, size: int, timeout: float | None) -> bytes:
    sock.settimeout(timeout)
    data = bytearray()
    try:
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise _ProtocolViolation("connection_closed")
            data.extend(chunk)
    except TimeoutError as exc:
        raise _ProtocolViolation("deadline_exceeded") from exc
    except OSError as exc:
        raise _ProtocolViolation("transport_failed") from exc
    return bytes(data)


def _sendall(sock: socket.socket, data: bytes, timeout: float) -> None:
    sock.settimeout(timeout)
    try:
        sock.sendall(data)
    except TimeoutError as exc:
        raise _ProtocolViolation("deadline_exceeded") from exc
    except OSError as exc:
        raise _ProtocolViolation("transport_failed") from exc


def _handshake_mac(key: bytes, label: bytes, owner_nonce: bytes, client_nonce: bytes) -> bytes:
    return hmac.new(key, label + b"\0" + MAGIC + owner_nonce + client_nonce, hashlib.sha256).digest()


class _Channel:
    """Sequenced, MAC-authenticated, chunked frames over an established socket."""

    def __init__(self, sock: socket.socket, session_key: bytes, send_label: bytes,
                 receive_label: bytes, frame_timeout: float) -> None:
        self.sock = sock
        self.key = session_key
        self.send_label = send_label
        self.receive_label = receive_label
        self.frame_timeout = frame_timeout
        self.send_sequence = 0
        self.receive_sequence = 0

    def _mac(self, label: bytes, sequence: int, kind: int, payload: bytes) -> bytes:
        return hmac.new(
            self.key, label + struct.pack(">QBI", sequence, kind, len(payload)) + payload,
            hashlib.sha256,
        ).digest()

    def send(self, message: bytes) -> None:
        offset = 0
        while True:
            chunk = message[offset:offset + MAX_FRAME_PAYLOAD]
            offset += len(chunk)
            kind = _FRAME_FINAL if offset >= len(message) else _FRAME_MORE
            self.send_sequence += 1
            mac = self._mac(self.send_label, self.send_sequence, kind, chunk)
            _sendall(self.sock, _HEADER.pack(len(chunk), kind) + chunk + mac, self.frame_timeout)
            if kind == _FRAME_FINAL:
                return

    def receive(self, limit: int, first_timeout: float | None) -> bytes:
        data = bytearray()
        timeout = first_timeout
        while True:
            length, kind = _HEADER.unpack(_recv_exact(self.sock, _HEADER.size, timeout))
            timeout = self.frame_timeout
            if length > MAX_FRAME_PAYLOAD or kind not in {_FRAME_FINAL, _FRAME_MORE}:
                raise _ProtocolViolation("frame_invalid")
            if len(data) + length > limit:
                raise _ProtocolViolation("message_too_large")
            payload = _recv_exact(self.sock, length, timeout)
            mac = _recv_exact(self.sock, MAC_BYTES, timeout)
            self.receive_sequence += 1
            if not hmac.compare_digest(
                mac, self._mac(self.receive_label, self.receive_sequence, kind, payload),
            ):
                raise _ProtocolViolation("frame_authentication_failed")
            data.extend(payload)
            if kind == _FRAME_FINAL:
                return bytes(data)


# ---------------------------------------------------------------- arguments

def _identifier(value: object) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_IDENTIFIER:
        raise ValueError("identifier")
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("text")
    return value


def _optional(check: Callable[[object], Any]) -> Callable[[object], Any]:
    return lambda value: None if value is None else check(value)


def _integer(value: object) -> int:
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError("integer")
    return value


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("boolean")
    return value


def _claim(value: object) -> TaskClaim:
    return TaskClaim.from_dict(value)


def _reconciliation_request(value: object) -> dict[str, Any]:
    return ReconciliationRequest.from_dict(value).to_dict()


def _refuse_unverified_cleanup(_registry: BrokerRegistry, _arguments: dict[str, Any]) -> None:
    raise BrokerError(
        "registry_owner_custody_unverified",
        "Independent cleanup custody is unavailable; the slot remains held.",
        503,
    )


def _transition_task(registry: BrokerRegistry, args: dict[str, Any]) -> None:
    if args["state"] in {"removed", "running"} or (
        args["state"] == "ready" and registry.task_has_unresolved_operations(args["task_id"])
    ):
        _refuse_unverified_cleanup(registry, args)
    registry.transition(args["task_id"], args["state"])


def _complete_operation(registry: BrokerRegistry, args: dict[str, Any]) -> None:
    if args["state"] not in {"completed", "failed_before_effects", "uncertain"}:
        raise ValueError("Invalid Broker operation terminal state")
    if args["state"] != "uncertain":
        _refuse_unverified_cleanup(registry, args)
    registry.complete_operation(args["operation_id"], args["state"], args["result_json"])


def _mark_container(registry: BrokerRegistry, args: dict[str, Any]) -> None:
    if args["state"] not in {"owned", "quarantined", "terminated", "removed"}:
        raise ValueError("Invalid container ownership state")
    if args["state"] != "quarantined":
        _refuse_unverified_cleanup(registry, args)
    registry.mark_container(args["task_id"], args["state"],
                            termination=args["termination"], cleanup=args["cleanup"])


def _record_reconciliation(registry: BrokerRegistry, args: dict[str, Any]) -> None:
    if args["lifecycle_state"] not in {"owned", "terminated", "quarantined", "removed"}:
        raise ValueError("Invalid reconciled container state")
    if args["lifecycle_state"] != "quarantined":
        _refuse_unverified_cleanup(registry, args)
    registry.record_reconciliation(args["task_id"], args["lifecycle_state"], args["evidence"])


def _slot_ids(value: object) -> frozenset[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("slot_ids")
    return frozenset(_identifier(item) for item in value)


_ID = _identifier
_OPTIONAL_INT = _optional(_integer)
_OPTIONAL_TEXT = _optional(_text)
_FAIL_STATES = frozenset(
    state.value for state in RegistryTrust
    if state not in {RegistryTrust.RECOVERABLE, RegistryTrust.COMPLETE, RegistryTrust.NOT_OPENED}
)


def _fail_state(value: object) -> RegistryTrust:
    if value not in _FAIL_STATES:
        raise ValueError("fail_state")
    return RegistryTrust(value)


def _fail_code(value: object) -> str:
    # A remote failure may only revoke authority, never mask a prior failure
    # as the authority-preserving "recovery_incomplete" code.
    code = _identifier(value)
    if code == "recovery_incomplete":
        raise ValueError("fail_code")
    return code


def _first_failure(registry: BrokerRegistry, state: RegistryTrust, code: str) -> None:
    # Keep the original cause for forensics; authority is already revoked.
    if registry.failure_code in {None, "recovery_incomplete"}:
        registry.fail(state, code)


def _slot(args: Mapping[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        slot_id=args["slot_id"], path=args["path"], filesystem_uuid=args["filesystem_uuid"],
        project_id=args["project_id"], byte_limit=args["byte_limit"],
        inode_limit=args["inode_limit"],
    )


def _role(args: Mapping[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        role_id=args["role_id"], kind=args["kind"], path=args["path"],
        mount_path=args["mount_path"], filesystem_uuid=args["filesystem_uuid"],
        project_id=args["project_id"], byte_limit=args["byte_limit"],
        inode_limit=args["inode_limit"], owner_uid=args["owner_uid"],
        owner_gid=args["owner_gid"],
    )


_SLOT_ARGS = {
    "slot_id": _ID, "path": _text, "filesystem_uuid": _ID, "project_id": _integer,
    "byte_limit": _integer, "inode_limit": _integer,
}
_ROLE_ARGS = {
    "role_id": _ID, "kind": _ID, "path": _text, "mount_path": _text,
    "filesystem_uuid": _ID, "project_id": _integer, "byte_limit": _integer,
    "inode_limit": _integer, "owner_uid": _integer, "owner_gid": _integer,
    "generation": _ID,
}

# name -> (argument validators, result kind, owner-side invocation)
_OPERATIONS: dict[str, tuple[dict[str, Callable[[object], Any]], str,
                             Callable[[BrokerRegistry, dict[str, Any]], Any]]] = {
    "status": ({}, "dict", lambda r, a: r.status()),
    "require_execution_authority": ({}, "none", lambda r, a: r.require_execution_authority()),
    "fail": ({"state": _fail_state, "code": _fail_code}, "none",
             lambda r, a: _first_failure(r, a["state"], a["code"])),
    "verify_ownership": ({}, "none", lambda r, a: r.verify_ownership()),
    "consume_request_nonce": ({"nonce": _ID, "now": _integer}, "none",
                              lambda r, a: r.consume_request_nonce(a["nonce"], int(time.time()))),
    "authorize": (
        {"claim": _claim, "signature": _ID, "now": _OPTIONAL_INT, "eligible_slot_ids": _slot_ids},
        "str",
        lambda r, a: r.authorize(a["claim"], a["signature"],
                                 eligible_slot_ids=a["eligible_slot_ids"]),
    ),
    "begin_operation": ({"operation_id": _ID}, "none",
                        lambda r, a: r.begin_operation(a["operation_id"])),
    "require_running_operation_custody": (
        {"task_id": _ID, "operation_id": _ID}, "none",
        lambda r, a: r.require_running_operation_custody(a["task_id"], a["operation_id"]),
    ),
    "transition": ({"task_id": _ID, "state": _ID, "now": _OPTIONAL_INT}, "none", _transition_task),
    "reserve_container": ({"task_id": _ID, "allocation_id": _ID, "now": _OPTIONAL_INT}, "none",
                          _refuse_unverified_cleanup),
    "bind_container": ({"task_id": _ID, "allocation_id": _ID, "container_id": _ID}, "none",
                       _refuse_unverified_cleanup),
    "bind_quarantined_container": ({"task_id": _ID, "allocation_id": _ID, "container_id": _ID}, "none",
                                   lambda r, a: r.bind_quarantined_container(
                                       a["task_id"], a["allocation_id"], a["container_id"],
                                   )),
    "owned_container": ({"task_id": _ID}, "row", lambda r, a: r.owned_container(a["task_id"])),
    "container_record": ({"task_id": _ID}, "optional_row",
                         lambda r, a: r.container_record(a["task_id"])),
    "container_records": ({}, "rows", lambda r, a: r.container_records()),
    "record_reconciliation": (
        {"task_id": _ID, "lifecycle_state": _ID, "evidence": _text}, "none", _record_reconciliation,
    ),
    "complete_operation": (
        {"operation_id": _ID, "state": _ID, "result_json": _OPTIONAL_TEXT}, "none", _complete_operation,
    ),
    "uncertain_operations": ({}, "rows", lambda r, a: r.uncertain_operations()),
    "task": ({"task_id": _ID}, "row", lambda r, a: r.task(a["task_id"])),
    "slot_inventory_matches": (_SLOT_ARGS, "bool",
                               lambda r, a: r.slot_inventory_matches(_slot(a))),
    "storage_role_inventory_matches": (
        _ROLE_ARGS, "bool",
        lambda r, a: r.storage_role_inventory_matches(_role(a), a["generation"]),
    ),
    "storage_role_configurations": ({}, "rows", lambda r, a: r.storage_role_configurations()),
    "unassigned_legacy_tasks": ({}, "strings", lambda r, a: r.unassigned_legacy_tasks()),
    "task_slot": ({"task_id": _ID, "allow_quarantined": _boolean}, "dict",
                  lambda r, a: r.task_slot(a["task_id"], allow_quarantined=a["allow_quarantined"])),
    "quarantine_slot": ({"task_id": _ID}, "none", lambda r, a: r.quarantine_slot(a["task_id"])),
    "quarantine_all_for_storage_loss": ({"reason": _text}, "strings",
                                        lambda r, a: r.quarantine_all_for_storage_loss(a["reason"])),
    "has_quarantined_slots": ({}, "bool", lambda r, a: r.has_quarantined_slots()),
    "has_pending_slot_releases": ({}, "bool", lambda r, a: r.has_pending_slot_releases()),
    "slot_configurations": ({}, "rows", lambda r, a: r.slot_configurations()),
    "mark_slot_release_pending": (
        {"task_id": _ID, "operation_id": _ID, "evidence": _text}, "none",
        lambda r, a: r.mark_slot_release_pending(a["task_id"], a["operation_id"], a["evidence"]),
    ),
    "release_slot": ({"task_id": _ID, "evidence": _text}, "none", _refuse_unverified_cleanup),
    "pending_slot_releases": ({}, "rows", lambda r, a: r.pending_slot_releases()),
    "finish_incomplete_preparation": ({"task_id": _ID, "state": _ID}, "none",
                                      lambda r, a: r.finish_incomplete_preparation(a["task_id"], a["state"])),
    "task_has_unresolved_operations": ({"task_id": _ID}, "bool",
                                       lambda r, a: r.task_has_unresolved_operations(a["task_id"])),
    "task_has_other_unresolved_operations": (
        {"task_id": _ID, "operation_id": _ID}, "bool",
        lambda r, a: r.task_has_other_unresolved_operations(a["task_id"], a["operation_id"]),
    ),
    "mark_container": (
        {"task_id": _ID, "state": _ID, "termination": _OPTIONAL_TEXT, "cleanup": _OPTIONAL_TEXT},
        "none", _mark_container,
    ),
    "reconciliation_view": ({"task_id": _ID}, "dict", lambda r, a: r.reconciliation_view(a["task_id"])),
    "begin_reconciliation": (
        {"request": _reconciliation_request, "signature": _ID, "now": _integer}, "dict",
        lambda r, a: r.begin_reconciliation(a["request"], a["signature"], int(time.time())),
    ),
    "require_reconciliation_custody": (
        {"request": _reconciliation_request}, "none",
        lambda r, a: r.require_reconciliation_custody(ReconciliationRequest.from_dict(a["request"])),
    ),
    "finish_reconciliation": (
        {"request": _reconciliation_request, "evidence": _text}, "none", _refuse_unverified_cleanup,
    ),
    "abandon_reconciliation": (
        {"task_id": _ID, "allocation_id": _ID}, "none",
        lambda r, a: r.abandon_reconciliation(a["task_id"], a["allocation_id"]),
    ),
    "store_reconciliation_evidence": (
        {"request_id": _ID, "evidence_json": _text}, "none", _refuse_unverified_cleanup,
    ),
}
OPERATIONS = frozenset(_OPERATIONS)
# Everything else may commit; such a result must never be reported as a failure.
_READ_ONLY = frozenset({
    "status", "require_execution_authority", "owned_container", "container_record",
    "container_records", "uncertain_operations", "task", "slot_inventory_matches",
    "storage_role_inventory_matches", "storage_role_configurations", "unassigned_legacy_tasks",
    "task_slot", "has_quarantined_slots", "has_pending_slot_releases", "slot_configurations",
    "pending_slot_releases", "task_has_unresolved_operations", "task_has_other_unresolved_operations",
    "reconciliation_view", "require_running_operation_custody", "require_reconciliation_custody",
})


def _encode_result(kind: str, value: Any) -> object:
    if kind == "none":
        return None
    if kind == "bool":
        return bool(value)
    if kind == "str":
        return str(value)
    if kind == "dict":
        return dict(value)
    if kind == "row":
        return dict(value)
    if kind == "optional_row":
        return None if value is None else dict(value)
    if kind == "rows":
        return [dict(row) for row in value]
    if kind == "strings":
        return [str(item) for item in value]
    raise AssertionError(kind)


def _bounded(text: object) -> str:
    return str(text)[:MAX_MESSAGE]


# -------------------------------------------------------------------- owner

class RegistryOwnerServer:
    """Owner-side dispatcher. Serves one authenticated client at a time."""

    def __init__(self, registry: BrokerRegistry, key: bytes, *, broker_uid: int,
                 broker_gid: int | None = None,
                 peer_credentials: PeerCredentials = socket_peer_credentials,
                 frame_timeout: float = 5.0, idle_timeout: float | None = None,
                 max_response: int = MAX_RESPONSE_TOTAL,
                 pinned_vfs: PinnedDirfdVfs | None = None) -> None:
        self.key = _require_key(key)
        owner_uid = os.geteuid()
        if type(broker_uid) is not int or broker_uid == owner_uid:
            raise BrokerError(
                "registry_owner_shared_identity",
                "Broker and registry owner must be distinct OS identities.", 500,
            )
        if registry.storage_owner != (owner_uid, os.getegid()) or registry.config.service_uid != broker_uid:
            raise BrokerError(
                "registry_owner_custody_mismatch",
                "Registry storage custody or Broker policy identity is inconsistent.", 500,
            )
        if pinned_vfs is not None and not pinned_vfs.is_bound(registry):
            raise BrokerError(
                "registry_owner_custody_mismatch",
                "Registry is not bound to the required pinned SQLite VFS.", 500,
            )
        self.pinned_vfs = pinned_vfs
        self.registry = registry
        self.broker_uid = broker_uid
        self.broker_gid = broker_gid
        self.peer_credentials = peer_credentials
        self.frame_timeout = frame_timeout
        self.idle_timeout = idle_timeout
        self.max_response = max_response
        self._dispatch_lock = threading.Lock()
        self.failed: str | None = None
        self.refusals: list[str] = []

    def _refuse(self, reason: str) -> str:
        if len(self.refusals) < 256:
            self.refusals.append(reason)
        return reason

    def _latch_failure(self) -> None:
        with self._dispatch_lock:
            if self.failed is None:
                self.failed = "registry_owner_internal_error"
                _first_failure(self.registry, RegistryTrust.UNAVAILABLE, self.failed)

    def serve(self, listener: socket.socket, stop: threading.Event) -> None:
        listener.settimeout(0.2)
        failures = 0
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                # Transient accept failures (e.g. EMFILE) must not end the owner;
                # a persistently broken listener latches failure instead.
                failures += 1
                if failures >= 50:
                    self._latch_failure()
                    return
                stop.wait(0.2)
                continue
            failures = 0
            try:
                self.serve_connection(connection)
            except Exception:
                self._latch_failure()

    def serve_connection(self, connection: socket.socket) -> str:
        try:
            try:
                pid, uid, gid = self.peer_credentials(connection)
            except OSError:
                return self._refuse("peer_credentials_unavailable")
            if pid <= 0 or uid != self.broker_uid or (
                self.broker_gid is not None and gid != self.broker_gid
            ):
                return self._refuse("peer_identity_mismatch")
            try:
                channel = self._handshake(connection)
            except _ProtocolViolation as exc:
                return self._refuse(exc.reason)
            expected = 1
            while True:
                try:
                    raw = channel.receive(MAX_REQUEST_TOTAL, self.idle_timeout)
                    request = json.loads(raw)
                except _ProtocolViolation as exc:
                    return exc.reason if exc.reason == "connection_closed" else self._refuse(exc.reason)
                except (ValueError, UnicodeError, RecursionError):
                    return self._refuse("request_malformed")
                if (
                    not isinstance(request, dict) or set(request) != {"id", "op", "args"}
                    or request["id"] != expected or type(request["id"]) is not int
                    or not isinstance(request["op"], str) or not isinstance(request["args"], dict)
                ):
                    return self._refuse("request_malformed")
                expected += 1
                response = self._dispatch(request["id"], request["op"], request["args"])
                try:
                    channel.send(response)
                except _ProtocolViolation as exc:
                    return self._refuse(exc.reason)
        finally:
            connection.close()

    def _handshake(self, connection: socket.socket) -> _Channel:
        owner_nonce = secrets.token_bytes(NONCE_BYTES)
        _sendall(connection, MAGIC + owner_nonce, self.frame_timeout)
        reply = _recv_exact(connection, NONCE_BYTES + MAC_BYTES, self.frame_timeout)
        client_nonce, client_mac = reply[:NONCE_BYTES], reply[NONCE_BYTES:]
        if not hmac.compare_digest(
            client_mac, _handshake_mac(self.key, b"client", owner_nonce, client_nonce),
        ):
            raise _ProtocolViolation("authentication_failed")
        _sendall(
            connection, _handshake_mac(self.key, b"owner", owner_nonce, client_nonce),
            self.frame_timeout,
        )
        session = _handshake_mac(self.key, b"session", owner_nonce, client_nonce)
        return _Channel(connection, session, _OWNER_TO_CLIENT, _CLIENT_TO_OWNER, self.frame_timeout)

    @staticmethod
    def _error(request_id: int, kind: str, code: str, message: str, status: int) -> bytes:
        return canonical_json({"id": request_id, "ok": False, "error": {
            "type": kind, "code": code, "message": _bounded(message), "status": status,
        }})

    def _dispatch(self, request_id: int, name: str, raw: dict[str, Any]) -> bytes:
        with self._dispatch_lock:
            if self.failed is not None:
                return self._error(request_id, "broker", self.failed, "Registry owner failed closed.", 503)
            operation = _OPERATIONS.get(name)
            if operation is None:
                return self._error(request_id, "broker", "registry_owner_operation_unknown",
                                   "Registry operation is not part of the owner protocol.", 400)
            validators, result_kind, invoke = operation
            if set(raw) != set(validators):
                return self._error(request_id, "broker", "registry_owner_argument_invalid",
                                   "Registry operation arguments do not match the protocol.", 400)
            try:
                arguments = {name: check(raw[name]) for name, check in validators.items()}
            except Exception:
                return self._error(request_id, "broker", "registry_owner_argument_invalid",
                                   "Registry operation arguments are invalid.", 400)
            try:
                value = invoke(self.registry, arguments)
            except BrokerError as exc:
                return self._error(request_id, "broker", exc.code, exc.public_message, exc.status_code)
            except ValueError as exc:
                return self._error(request_id, "value", "value_error", str(exc), 400)
            except Exception:
                self.failed = "registry_owner_internal_error"
                _first_failure(self.registry, RegistryTrust.UNAVAILABLE, self.failed)
                return self._error(request_id, "broker", self.failed, "Registry owner failed closed.", 503)
            try:
                encoded = canonical_json({"id": request_id, "ok": True,
                                          "result": _encode_result(result_kind, value)})
            except (BrokerError, TypeError, ValueError):
                encoded = None
            if encoded is None or len(encoded) > self.max_response:
                if name not in _READ_ONLY:
                    # A committed mutation must never be reported as a failure.
                    self.failed = "registry_owner_internal_error"
                    _first_failure(self.registry, RegistryTrust.UNAVAILABLE, self.failed)
                    return self._error(request_id, "broker", self.failed,
                                       "Registry owner failed closed.", 503)
                if encoded is None:
                    return self._error(request_id, "broker", "registry_owner_result_unencodable",
                                       "Registry response is not representable.", 503)
                return self._error(request_id, "broker", "registry_owner_response_too_large",
                                   "Registry response exceeds the owner transport budget.", 503)
            return encoded


# ------------------------------------------------------------------- client

class OwnerRow(Mapping[str, Any]):
    """Read-only row with sqlite3.Row-compatible name and position indexing."""

    __slots__ = ("_values", "_columns")

    def __init__(self, values: dict[str, Any]) -> None:
        self._values = dict(values)
        self._columns = tuple(self._values)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[self._columns[key]]
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)

    def keys(self) -> tuple[str, ...]:  # type: ignore[override]
        return self._columns


class RegistryOwnerClient:
    """Broker-side proxy exposing the registry domain API over owner IPC."""

    def __init__(self, connect: Callable[[], socket.socket], key: bytes, *, owner_uid: int,
                 owner_gid: int | None = None,
                 peer_credentials: PeerCredentials = socket_peer_credentials,
                 timeout: float = 5.0, max_response: int = MAX_RESPONSE_TOTAL) -> None:
        self.key = _require_key(key)
        if type(owner_uid) is not int or owner_uid == os.geteuid():
            raise BrokerError(
                "registry_owner_shared_identity",
                "Broker and registry owner must be distinct OS identities.", 500,
            )
        self._connect = connect
        self.owner_uid = owner_uid
        self.owner_gid = owner_gid
        self.peer_credentials = peer_credentials
        self.timeout = timeout
        self.max_response = max_response
        self.failure_callback: Callable[[str], None] | None = None
        self._lock = threading.RLock()
        self._channel: _Channel | None = None
        self._socket: socket.socket | None = None
        self._next_id = 1
        self.latched: str | None = None

    @classmethod
    def for_path(cls, path: str, key: bytes, **options: Any) -> RegistryOwnerClient:
        def connect() -> socket.socket:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
            try:
                sock.settimeout(options.get("timeout", 5.0))
                sock.connect(path)
            except BaseException:
                sock.close()
                raise
            return sock
        return cls(connect, key, **options)

    def _latch(self, code: str) -> BrokerError:
        if self.latched is None:
            self.latched = code
            if self.failure_callback is not None:
                self.failure_callback(code)
        self._close_socket()
        return BrokerError(self.latched, "Registry owner outcome or availability is unresolved.", 503)

    def _close_socket(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None
                self._channel = None

    def close(self) -> None:
        with self._lock:
            self._close_socket()
            if self.latched is None:
                self.latched = "registry_owner_closed"

    def _establish(self) -> _Channel:
        try:
            sock = self._connect()
        except OSError as exc:
            raise self._latch("registry_owner_unavailable") from exc
        self._socket = sock
        try:
            pid, uid, gid = self.peer_credentials(sock)
        except OSError as exc:
            raise self._latch("registry_owner_unavailable") from exc
        if pid <= 0 or uid != self.owner_uid or (self.owner_gid is not None and gid != self.owner_gid):
            raise self._latch("registry_owner_identity_mismatch")
        try:
            hello = _recv_exact(sock, len(MAGIC) + NONCE_BYTES, self.timeout)
            if not hmac.compare_digest(hello[:len(MAGIC)], MAGIC):
                raise _ProtocolViolation("authentication_failed")
            owner_nonce = hello[len(MAGIC):]
            client_nonce = secrets.token_bytes(NONCE_BYTES)
            _sendall(sock, client_nonce + _handshake_mac(self.key, b"client", owner_nonce, client_nonce),
                     self.timeout)
            proof = _recv_exact(sock, MAC_BYTES, self.timeout)
        except _ProtocolViolation as exc:
            raise self._latch("registry_owner_authentication_failed") from exc
        if not hmac.compare_digest(proof, _handshake_mac(self.key, b"owner", owner_nonce, client_nonce)):
            raise self._latch("registry_owner_authentication_failed")
        session = _handshake_mac(self.key, b"session", owner_nonce, client_nonce)
        self._channel = _Channel(sock, session, _CLIENT_TO_OWNER, _OWNER_TO_CLIENT, self.timeout)
        return self._channel

    def _call(self, name: str, **arguments: Any) -> Any:
        if name not in _OPERATIONS:
            raise BrokerError("registry_owner_operation_unknown", "Unknown registry operation.", 400)
        with self._lock:
            if self.latched is not None:
                raise BrokerError(self.latched, "Registry owner outcome or availability is unresolved.", 503)
            request_id = self._next_id
            message = canonical_json({"id": request_id, "op": name, "args": arguments})
            if len(message) > MAX_REQUEST_TOTAL:
                raise BrokerError("registry_owner_request_too_large",
                                  "Registry request exceeds the owner transport budget.", 413)
            channel = self._channel or self._establish()
            self._next_id += 1
            try:
                channel.send(message)
            except _ProtocolViolation as exc:
                # Partial delivery cannot be excluded: the owner may have committed.
                raise self._latch("registry_owner_outcome_uncertain") from exc
            try:
                response = json.loads(channel.receive(self.max_response, self.timeout))
            except (_ProtocolViolation, ValueError, UnicodeError, RecursionError) as exc:
                raise self._latch("registry_owner_outcome_uncertain") from exc
            if not isinstance(response, dict) or response.get("id") != request_id:
                raise self._latch("registry_owner_outcome_uncertain")
            if response.get("ok") is True and set(response) == {"id", "ok", "result"}:
                return self._decode(_OPERATIONS[name][1], response["result"])
            error = response.get("error")
            if response.get("ok") is not False or not isinstance(error, dict):
                raise self._latch("registry_owner_outcome_uncertain")
            message_text = _bounded(error.get("message", ""))
            if error.get("type") == "value":
                raise ValueError(message_text)
            code, status = error.get("code"), error.get("status")
            if not isinstance(code, str) or type(status) is not int:
                raise self._latch("registry_owner_outcome_uncertain")
            raise BrokerError(_bounded(code), message_text, status)

    def _decode(self, kind: str, value: Any) -> Any:
        try:
            if kind == "none":
                if value is not None:
                    raise TypeError
                return None
            if kind == "bool":
                if type(value) is not bool:
                    raise TypeError
                return value
            if kind == "str":
                if not isinstance(value, str):
                    raise TypeError
                return value
            if kind == "dict":
                if not isinstance(value, dict):
                    raise TypeError
                return value
            if kind == "row":
                if not isinstance(value, dict):
                    raise TypeError
                return OwnerRow(value)
            if kind == "optional_row":
                if value is not None and not isinstance(value, dict):
                    raise TypeError
                return None if value is None else OwnerRow(value)
            if kind == "rows":
                if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
                    raise TypeError
                return tuple(OwnerRow(row) for row in value)
            if kind == "strings":
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    raise TypeError
                return tuple(value)
        except TypeError as exc:
            raise self._latch("registry_owner_outcome_uncertain") from exc
        raise AssertionError(kind)

    # --- registry domain API (mirrors BrokerRegistry; no SQL/connection surface)

    @staticmethod
    def _failed_status(code: str) -> dict[str, object]:
        return {
            "state": RegistryTrust.UNAVAILABLE.value, "error_code": code,
            "operator_intervention_required": True, "ownership_authority_available": False,
            "container_identity_unavailable": True, "containment_unresolved": True,
        }

    def status(self) -> dict[str, object]:
        if self.latched is not None:
            return self._failed_status(self.latched)
        try:
            return self._call("status")
        except BrokerError as exc:
            return self._failed_status(self.latched or exc.code)

    @property
    def failure_code(self) -> str | None:
        return self.status()["error_code"]  # type: ignore[return-value]

    @property
    def trust(self) -> RegistryTrust:
        return RegistryTrust(self.status()["state"])

    def require_execution_authority(self) -> None:
        self._call("require_execution_authority")

    def fail(self, state: RegistryTrust, code: str) -> None:
        if code == "recovery_incomplete" or state in {
            RegistryTrust.RECOVERABLE, RegistryTrust.COMPLETE, RegistryTrust.NOT_OPENED,
        }:
            state, code = RegistryTrust.UNAVAILABLE, "registry_unavailable"
        try:
            self._call("fail", state=state.value, code=code)
        finally:
            if self.failure_callback is not None:
                self.failure_callback(code)

    _access_failed = BrokerRegistry._access_failed

    def verify_ownership(self) -> None:
        self._call("verify_ownership")

    def consume_request_nonce(self, nonce: str, now: int) -> None:
        self._call("consume_request_nonce", nonce=nonce, now=now)

    def authorize(self, claim: TaskClaim, signature: str, now: int | None = None, *,
                  eligible_slot_ids: frozenset[str] | None = None) -> str:
        return self._call(
            "authorize", claim=claim.to_dict(), signature=signature, now=now,
            eligible_slot_ids=None if eligible_slot_ids is None else sorted(eligible_slot_ids),
        )

    def begin_operation(self, operation_id: str) -> None:
        self._call("begin_operation", operation_id=operation_id)

    def require_running_operation_custody(self, task_id: str, operation_id: str) -> None:
        self._call("require_running_operation_custody", task_id=task_id, operation_id=operation_id)

    def begin_containment(self, task_id: str, *, allow_removed: bool = False) -> str:
        raise BrokerError(
            "worker_custody_unresolved",
            "The registry owner cannot independently prove containment worker custody.",
            409,
        )

    def transition(self, task_id: str, state: str, now: int | None = None) -> None:
        self._call("transition", task_id=task_id, state=state, now=now)

    def reserve_container(self, task_id: str, allocation_id: str, now: int | None = None) -> None:
        self._call("reserve_container", task_id=task_id, allocation_id=allocation_id, now=now)

    def bind_container(self, task_id: str, allocation_id: str, container_id: str) -> None:
        self._call("bind_container", task_id=task_id, allocation_id=allocation_id,
                   container_id=container_id)

    def bind_quarantined_container(self, task_id: str, allocation_id: str, container_id: str) -> None:
        self._call("bind_quarantined_container", task_id=task_id, allocation_id=allocation_id,
                   container_id=container_id)

    def owned_container(self, task_id: str) -> OwnerRow:
        return self._call("owned_container", task_id=task_id)

    def container_record(self, task_id: str) -> OwnerRow | None:
        return self._call("container_record", task_id=task_id)

    def container_records(self) -> tuple[OwnerRow, ...]:
        return self._call("container_records")

    def record_reconciliation(self, task_id: str, lifecycle_state: str, evidence: str) -> None:
        self._call("record_reconciliation", task_id=task_id, lifecycle_state=lifecycle_state,
                   evidence=evidence)

    def complete_operation(self, operation_id: str, state: str, result_json: str | None = None) -> None:
        self._call("complete_operation", operation_id=operation_id, state=state,
                   result_json=result_json)

    def uncertain_operations(self) -> tuple[OwnerRow, ...]:
        return self._call("uncertain_operations")

    def task(self, task_id: str) -> OwnerRow:
        return self._call("task", task_id=task_id)

    def slot_inventory_matches(self, slot: Any) -> bool:
        return self._call(
            "slot_inventory_matches", slot_id=slot.slot_id, path=str(slot.path),
            filesystem_uuid=slot.filesystem_uuid, project_id=slot.project_id,
            byte_limit=slot.byte_limit, inode_limit=slot.inode_limit,
        )

    def storage_role_inventory_matches(self, role: Any, generation: str) -> bool:
        return self._call(
            "storage_role_inventory_matches", role_id=role.role_id, kind=role.kind,
            path=str(role.path), mount_path=str(role.mount_path),
            filesystem_uuid=role.filesystem_uuid, project_id=role.project_id,
            byte_limit=role.byte_limit, inode_limit=role.inode_limit,
            owner_uid=role.owner_uid, owner_gid=role.owner_gid, generation=generation,
        )

    def storage_role_configurations(self) -> tuple[OwnerRow, ...]:
        return self._call("storage_role_configurations")

    def unassigned_legacy_tasks(self) -> tuple[str, ...]:
        return self._call("unassigned_legacy_tasks")

    def task_slot(self, task_id: str, *, allow_quarantined: bool = False) -> dict[str, object]:
        return self._call("task_slot", task_id=task_id, allow_quarantined=allow_quarantined)

    def quarantine_slot(self, task_id: str) -> None:
        self._call("quarantine_slot", task_id=task_id)

    def quarantine_all_for_storage_loss(self, reason: str) -> tuple[str, ...]:
        return self._call("quarantine_all_for_storage_loss", reason=reason)

    def has_quarantined_slots(self) -> bool:
        return self._call("has_quarantined_slots")

    def has_pending_slot_releases(self) -> bool:
        return self._call("has_pending_slot_releases")

    def slot_configurations(self) -> tuple[OwnerRow, ...]:
        return self._call("slot_configurations")

    def mark_slot_release_pending(self, task_id: str, operation_id: str, evidence: str) -> None:
        self._call("mark_slot_release_pending", task_id=task_id, operation_id=operation_id,
                   evidence=evidence)

    def release_slot(
        self, task_id: str, evidence: str, *,
        operation_id: str | None = None, result_json: str | None = None, deadline: int | None = None,
    ) -> None:
        self._call("release_slot", task_id=task_id, evidence=evidence)

    def pending_slot_releases(self) -> tuple[OwnerRow, ...]:
        return self._call("pending_slot_releases")

    def finish_incomplete_preparation(self, task_id: str, state: str) -> None:
        self._call("finish_incomplete_preparation", task_id=task_id, state=state)

    def task_has_unresolved_operations(self, task_id: str) -> bool:
        return self._call("task_has_unresolved_operations", task_id=task_id)

    def task_has_other_unresolved_operations(self, task_id: str, operation_id: str) -> bool:
        return self._call("task_has_other_unresolved_operations", task_id=task_id, operation_id=operation_id)

    def mark_container(self, task_id: str, state: str, *, termination: str | None = None,
                       cleanup: str | None = None) -> None:
        self._call("mark_container", task_id=task_id, state=state, termination=termination,
                   cleanup=cleanup)

    def reconciliation_view(self, task_id: str) -> dict[str, object]:
        return self._call("reconciliation_view", task_id=task_id)

    def begin_reconciliation(self, request: dict[str, object], signature: str, now: int) -> dict[str, object]:
        return self._call("begin_reconciliation", request=request, signature=signature, now=now)

    def require_reconciliation_custody(self, request: ReconciliationRequest) -> None:
        self._call("require_reconciliation_custody", request=request.to_dict())

    def finish_reconciliation(self, request: ReconciliationRequest, evidence: str) -> None:
        self._call("finish_reconciliation", request=request.to_dict(), evidence=evidence)

    def abandon_reconciliation(self, task_id: str, allocation_id: str) -> None:
        self._call("abandon_reconciliation", task_id=task_id, allocation_id=allocation_id)

    def store_reconciliation_evidence(self, request_id: str, evidence_json: str) -> None:
        self._call("store_reconciliation_evidence", request_id=request_id, evidence_json=evidence_json)

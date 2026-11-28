"""Registry-owner domain IPC: deterministic Class A tests.

Both ends run as the same OS user here, so the Broker identity is simulated by
injected peer credentials. These tests do NOT establish OS identity separation,
socket custody or filesystem protection; they verify the protocol, dispatch
surface and fail-closed behaviour of the non-activated owner component.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from synai.broker import registry_owner as owner_module
from synai.broker.protocol import BrokerError, sign_claim
from synai.broker.registry import BrokerRegistry, RegistryTrust
from synai.broker.registry_owner import (
    MAC_BYTES, MAGIC, NONCE_BYTES, OPERATIONS, OwnerRow, RegistryOwnerClient,
    RegistryOwnerServer, _handshake_mac,
)
from tests.test_broker import CLAIM_PRIVATE, claim, config


KEY = bytes(range(1, 33))
EUID, EGID = os.geteuid(), os.getegid()
BROKER_UID = EUID + 1
TASK = "1" * 32
ALLOCATION = "a" * 32


def broker_credentials(_sock: socket.socket) -> tuple[int, int, int]:
    return (os.getpid(), BROKER_UID, EGID)


def owner_credentials(_sock: socket.socket) -> tuple[int, int, int]:
    return (os.getpid(), EUID, EGID)


def split_registry(root: Path) -> BrokerRegistry:
    selected = replace(config(root), service_uid=BROKER_UID)
    registry = BrokerRegistry(selected, storage_owner=(EUID, EGID))
    registry.initialize(storage_verified=True, provision=True)
    return registry


class OwnerHarness:
    def __init__(self, server: RegistryOwnerServer) -> None:
        self.server = server
        self.results: list[str] = []
        self.threads: list[threading.Thread] = []
        self.sockets: list[socket.socket] = []

    def connect(self) -> socket.socket:
        owner_end, broker_end = socket.socketpair()
        self.sockets.append(broker_end)
        thread = threading.Thread(
            target=lambda: self.results.append(self.server.serve_connection(owner_end)),
            daemon=True,
        )
        thread.start()
        self.threads.append(thread)
        return broker_end

    def client(self, key: bytes = KEY, **options) -> RegistryOwnerClient:
        options.setdefault("peer_credentials", owner_credentials)
        options.setdefault("timeout", 3.0)
        with patch.object(owner_module.os, "geteuid", return_value=BROKER_UID):
            return RegistryOwnerClient(self.connect, key, owner_uid=EUID, **options)

    def join(self) -> None:
        for broker_end in self.sockets:
            broker_end.close()
        for thread in self.threads:
            thread.join(5)
            if thread.is_alive():
                raise AssertionError("owner connection thread did not finish")


class RegistryOwnerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "broker"
        self.registry = split_registry(self.root)
        self.addCleanup(self.registry.close)
        self.server = RegistryOwnerServer(
            self.registry, KEY, broker_uid=BROKER_UID, peer_credentials=broker_credentials,
            frame_timeout=2.0,
        )
        self.harness = OwnerHarness(self.server)
        self.addCleanup(self.harness.join)

    def sidecars(self) -> set[str]:
        state = self.registry.config.state_dir
        return {
            name for name in ("broker.sqlite3-wal", "broker.sqlite3-shm",
                              "broker.sqlite3-journal", "registry-interrupted")
            if (state / name).exists()
        }

    def authorized(self, api, kind: str) -> str:
        selected = claim(kind, {}, task_id=TASK)
        api.authorize(selected, sign_claim(selected, CLAIM_PRIVATE))
        return selected.operation_id


class RegistryOwnerProtocolTests(RegistryOwnerTestCase):
    def test_complete_lifecycle_through_owner_preserves_ledger_semantics_and_restart(self):
        client = self.harness.client()
        prepare = claim("prepare", {}, task_id=TASK)
        digest = client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        self.assertRegex(digest, r"\A[a-f0-9]{64}\Z")
        with self.assertRaises(BrokerError) as replay:
            client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        self.assertEqual((replay.exception.code, replay.exception.status_code), ("operation_replayed", 409))
        self.assertIsNone(client.latched)
        client.complete_operation(prepare.operation_id, "completed")
        with self.assertRaises(ValueError):
            client.complete_operation(prepare.operation_id, "not-a-state")
        with self.assertRaises(BrokerError) as invalid:
            client.transition(TASK, "removed")
        self.assertEqual(invalid.exception.code, "task_transition_invalid")
        client.transition(TASK, "ready")
        slot = client.task_slot(TASK)
        self.assertEqual((slot["state"], slot["task_id"]), ("allocated", TASK))
        self.assertTrue(client.slot_inventory_matches(self.registry.config.quota_slots[0]))
        self.assertFalse(client.slot_inventory_matches(
            replace(self.registry.config.quota_slots[0], project_id=1),
        ))
        client.reserve_container(TASK, ALLOCATION)
        client.bind_container(TASK, ALLOCATION, "c" * 64)
        owned = client.owned_container(TASK)
        self.assertIsInstance(owned, OwnerRow)
        self.assertEqual((owned["container_id"], owned["task_state"]), ("c" * 64, "ready"))
        self.assertEqual(dict(owned), dict(self.registry.owned_container(TASK)))
        self.assertEqual(client.container_records()[0]["task_id"], TASK)
        self.assertIsNone(client.container_record("9" * 32))
        self.assertEqual(self.sidecars(), set())

        removal = self.authorized(client, "remove")
        client.begin_operation(removal)
        client.transition(TASK, "cleaning_up")
        client.mark_container(TASK, "removed", cleanup="owner-ipc-fixture")
        client.transition(TASK, "removed")
        client.mark_slot_release_pending(TASK, removal, "owner-ipc-fixture")
        self.assertTrue(client.has_pending_slot_releases())
        self.assertEqual(client.pending_slot_releases()[0]["task_state"], "removed")
        client.complete_operation(removal, "completed")
        client.release_slot(TASK, "owner-ipc-fixture")
        client.verify_ownership()
        self.assertFalse(client.task_has_unresolved_operations(TASK))
        self.assertEqual(client.slot_configurations()[0]["state"], "free")
        self.assertEqual(client.task(TASK)["state"], "removed")
        self.assertEqual(client.status()["state"], RegistryTrust.RECOVERABLE.value)
        self.assertEqual(self.sidecars(), set())

        # Restart: the sole ledger is reopened under the same split custody.
        client.close()
        self.harness.join()
        self.registry.close()
        restarted = BrokerRegistry(self.registry.config, storage_owner=(EUID, EGID))
        self.addCleanup(restarted.close)
        restarted.initialize(storage_verified=True)
        self.assertEqual(restarted.task(TASK)["state"], "removed")
        self.assertEqual(restarted.slot_configurations()[0]["state"], "free")

    def test_complete_historical_collection_is_chunked_and_reassembled_intact(self):
        client = self.harness.client()
        prepare = claim("prepare", {}, task_id=TASK)
        client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        client.complete_operation(prepare.operation_id, "completed")
        client.transition(TASK, "ready")
        evidence = "e" * (3 * owner_module.MAX_FRAME_PAYLOAD + 17)
        status = self.authorized(client, "status")
        client.begin_operation(status)
        client.complete_operation(status, "uncertain", evidence)
        rows = client.uncertain_operations()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["result_json"], evidence)

    def test_finish_incomplete_preparation_is_one_guarded_owner_transaction(self):
        client = self.harness.client()
        prepare = claim("prepare", {}, task_id=TASK)
        client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        client.finish_incomplete_preparation(TASK, "uncertain")
        self.assertEqual(client.task(TASK)["state"], "uncertain")
        self.assertTrue(client.has_quarantined_slots())
        with self.assertRaises(ValueError):
            client.finish_incomplete_preparation(TASK, "ready")

    def test_no_sql_or_private_registry_surface_is_reachable(self):
        for name in ("connect", "execute", "initialize", "_seal", "close", "sql"):
            self.assertNotIn(name, OPERATIONS)
        client = self.harness.client()
        client.status()  # establish channel
        with client._lock:
            channel = client._channel
            for request_id, name in enumerate(("connect", "_seal", "initialize"), start=2):
                channel.send(json.dumps({"id": request_id, "op": name, "args": {}}).encode())
                response = json.loads(channel.receive(1 << 20, 3))
                self.assertEqual(response["error"]["code"], "registry_owner_operation_unknown")
            channel.send(json.dumps({"id": 5, "op": "task", "args": {"task_id": 7}}).encode())
            self.assertEqual(
                json.loads(channel.receive(1 << 20, 3))["error"]["code"],
                "registry_owner_argument_invalid",
            )
            channel.send(json.dumps({"id": 6, "op": "task", "args": {}}).encode())
            self.assertEqual(
                json.loads(channel.receive(1 << 20, 3))["error"]["code"],
                "registry_owner_argument_invalid",
            )
            client._next_id = 7
        self.assertEqual(client.status()["error_code"], None)

    def test_remote_failure_can_only_revoke_authority(self):
        client = self.harness.client()
        client.fail(RegistryTrust.COMPLETE, "recovery_incomplete")
        status = client.status()
        self.assertFalse(status["ownership_authority_available"])
        self.assertEqual(status["error_code"], "registry_unavailable")
        with self.assertRaises(BrokerError):
            client.require_execution_authority()
        self.assertIsNotNone(self.registry.failure_code)

    def test_ill_typed_arguments_are_refused_without_failing_owner(self):
        client = self.harness.client()
        for name, arguments in (
            ("fail", {"state": [], "code": "x"}),
            ("fail", {"state": {}, "code": "x"}),
            ("task", {"task_id": ["x"]}),
            ("authorize", {"claim": [], "signature": "x", "now": None, "eligible_slot_ids": None}),
        ):
            with self.assertRaises(BrokerError) as refused:
                client._call(name, **arguments)
            self.assertEqual(refused.exception.code, "registry_owner_argument_invalid")
        self.assertIsNone(client.latched)
        self.assertIsNone(self.server.failed)
        self.assertIsNone(self.registry.failure_code)

    def test_deeply_nested_request_is_dropped_as_malformed(self):
        client = self.harness.client()
        with client._lock:
            channel = client._establish()
            channel.send(b"[" * 200_000 + b"]" * 200_000)
        self.harness.join()
        self.assertEqual(self.harness.results, ["request_malformed"])
        self.assertIsNone(self.server.failed)

    def test_mutation_result_over_budget_fails_closed_not_as_ordinary_error(self):
        self.server.max_response = 64
        client = self.harness.client()
        prepare = claim("prepare", {}, task_id=TASK)
        with self.assertRaises(BrokerError) as failed:
            client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        self.assertEqual(failed.exception.code, "registry_owner_internal_error")
        self.assertEqual(self.registry.trust, RegistryTrust.UNAVAILABLE)

    def test_remote_failure_keeps_first_failure_cause(self):
        self.registry.fail(RegistryTrust.CORRUPT, "registry_corrupt")
        client = self.harness.client()
        client.fail(RegistryTrust.UNAVAILABLE, "later_cause")
        self.assertEqual((self.registry.trust, self.registry.failure_code),
                         (RegistryTrust.CORRUPT, "registry_corrupt"))

    def test_serve_loop_survives_connection_handler_exception_and_latches(self):
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(str(Path(self.temporary.name) / "owner.sock"))
        listener.listen()
        stop = threading.Event()
        calls: list[int] = []

        def failing(connection: socket.socket) -> str:
            calls.append(1)
            connection.close()
            raise RuntimeError("handler")

        with patch.object(self.server, "serve_connection", side_effect=failing):
            thread = threading.Thread(target=self.server.serve, args=(listener, stop), daemon=True)
            thread.start()
            for _ in range(2):
                peer = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                peer.connect(str(Path(self.temporary.name) / "owner.sock"))
                peer.close()
            deadline = time.monotonic() + 5
            while len(calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(calls), 2)
            self.assertTrue(thread.is_alive())
            stop.set()
            thread.join(5)
        self.assertEqual(self.server.failed, "registry_owner_internal_error")
        self.assertEqual(self.registry.trust, RegistryTrust.UNAVAILABLE)

    def test_unexpected_owner_exception_fails_closed_and_sticks(self):
        client = self.harness.client()
        with patch.object(self.registry, "task", side_effect=RuntimeError("boom")):
            with self.assertRaises(BrokerError) as failed:
                client.task(TASK)
        self.assertEqual(failed.exception.code, "registry_owner_internal_error")
        with self.assertRaises(BrokerError) as later:
            client.has_quarantined_slots()
        self.assertEqual(later.exception.code, "registry_owner_internal_error")
        self.assertEqual(self.registry.trust, RegistryTrust.UNAVAILABLE)

    def test_oversized_read_is_refused_without_truncation_or_latch(self):
        self.server.max_response = 256
        client = self.harness.client()
        with self.assertRaises(BrokerError) as refused:
            client.storage_role_configurations()
        self.assertEqual(refused.exception.code, "registry_owner_response_too_large")
        self.assertIsNone(client.latched)

    def test_client_refuses_oversized_request_before_sending(self):
        client = self.harness.client()
        with patch.object(self.registry, "record_reconciliation") as record:
            with self.assertRaises(BrokerError) as refused:
                client.record_reconciliation(TASK, "quarantined", "x" * owner_module.MAX_REQUEST_TOTAL)
        self.assertEqual((refused.exception.code, refused.exception.status_code),
                         ("registry_owner_request_too_large", 413))
        record.assert_not_called()
        self.assertIsNone(client.latched)

    def test_client_budget_exceeded_latches_uncertain(self):
        client = self.harness.client(max_response=128)
        with self.assertRaises(BrokerError) as failed:
            client.storage_role_configurations()
        self.assertEqual(failed.exception.code, "registry_owner_outcome_uncertain")
        with self.assertRaises(BrokerError):
            client.has_quarantined_slots()

    def test_lost_response_after_commit_latches_until_fresh_bootstrap(self):
        client = self.harness.client()
        prepare = claim("prepare", {}, task_id=TASK)
        original = owner_module._Channel.send

        def drop_after_commit(channel, message):
            if channel.send_label == owner_module._OWNER_TO_CLIENT and b'"ok":true' in message:
                channel.sock.shutdown(socket.SHUT_RDWR)
                raise owner_module._ProtocolViolation("transport_failed")
            return original(channel, message)

        with patch.object(owner_module._Channel, "send", drop_after_commit):
            with self.assertRaises(BrokerError) as uncertain:
                client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
        self.assertEqual(uncertain.exception.code, "registry_owner_outcome_uncertain")
        self.assertFalse(client.status()["ownership_authority_available"])
        with self.assertRaises(BrokerError):
            client.task(TASK)
        # The owner committed; only a fresh, separately accepted client observes it.
        fresh = self.harness.client()
        self.assertEqual(fresh.task(TASK)["state"], "preparing")

    def test_unresponsive_owner_deadline_latches_uncertain(self):
        def stalled() -> socket.socket:
            owner_end, broker_end = socket.socketpair()
            self.addCleanup(owner_end.close)
            self.addCleanup(broker_end.close)

            def handshake_then_stall():
                nonce = os.urandom(NONCE_BYTES)
                owner_end.sendall(MAGIC + nonce)
                reply = owner_end.recv(NONCE_BYTES + MAC_BYTES)
                owner_end.sendall(_handshake_mac(KEY, b"owner", nonce, reply[:NONCE_BYTES]))

            threading.Thread(target=handshake_then_stall, daemon=True).start()
            return broker_end

        with patch.object(owner_module.os, "geteuid", return_value=BROKER_UID):
            client = RegistryOwnerClient(stalled, KEY, owner_uid=EUID,
                                         peer_credentials=owner_credentials, timeout=0.3)
        with self.assertRaises(BrokerError) as uncertain:
            client.transition(TASK, "ready")
        self.assertEqual(uncertain.exception.code, "registry_owner_outcome_uncertain")


class RegistryOwnerAuthenticationTests(RegistryOwnerTestCase):
    def test_real_peer_credentials_reject_same_uid_before_any_byte(self):
        server = RegistryOwnerServer(self.registry, KEY, broker_uid=BROKER_UID, frame_timeout=1.0)
        owner_end, broker_end = socket.socketpair()
        self.addCleanup(broker_end.close)
        with patch.object(self.registry, "task") as task:
            self.assertEqual(server.serve_connection(owner_end), "peer_identity_mismatch")
            task.assert_not_called()
        broker_end.settimeout(1)
        self.assertEqual(broker_end.recv(1), b"")

    def test_wrong_key_is_mutually_rejected(self):
        client = self.harness.client(key=bytes(32))
        with patch.object(self.registry, "task") as task:
            with self.assertRaises(BrokerError) as failed:
                client.task(TASK)
            task.assert_not_called()
        self.assertEqual(failed.exception.code, "registry_owner_authentication_failed")
        self.harness.join()
        self.assertEqual(self.harness.results, ["authentication_failed"])

    def test_owner_impersonation_without_key_is_rejected_by_client(self):
        def impostor() -> socket.socket:
            owner_end, broker_end = socket.socketpair()
            self.addCleanup(owner_end.close)

            def speak():
                owner_end.sendall(MAGIC + os.urandom(NONCE_BYTES))
                owner_end.recv(NONCE_BYTES + MAC_BYTES)
                owner_end.sendall(os.urandom(MAC_BYTES))

            threading.Thread(target=speak, daemon=True).start()
            return broker_end

        with patch.object(owner_module.os, "geteuid", return_value=BROKER_UID):
            client = RegistryOwnerClient(impostor, KEY, owner_uid=EUID,
                                         peer_credentials=owner_credentials, timeout=1.0)
        with self.assertRaises(BrokerError) as failed:
            client.task(TASK)
        self.assertEqual(failed.exception.code, "registry_owner_authentication_failed")

    def test_client_rejects_unexpected_owner_peer_identity(self):
        with patch.object(owner_module.os, "geteuid", return_value=BROKER_UID):
            client = RegistryOwnerClient(
                self.harness.connect, KEY, owner_uid=EUID,
                peer_credentials=lambda _s: (os.getpid(), EUID + 7, EGID), timeout=1.0,
            )
        with self.assertRaises(BrokerError) as failed:
            client.task(TASK)
        self.assertEqual(failed.exception.code, "registry_owner_identity_mismatch")

    def tampered_channel(self):
        client = self.harness.client()
        client.status()
        return client, client._channel

    def test_tampered_frame_is_dropped_before_dispatch(self):
        client, channel = self.tampered_channel()
        payload = json.dumps({"id": 2, "op": "task", "args": {"task_id": TASK}}).encode()
        header = owner_module._HEADER.pack(len(payload), 0)
        with patch.object(self.registry, "task") as task:
            channel.sock.sendall(header + payload + bytes(MAC_BYTES))
            self.harness.join()
            task.assert_not_called()
        self.assertEqual(self.harness.results[-1], "frame_authentication_failed")

    def test_oversized_frame_header_is_dropped_before_payload(self):
        _client, channel = self.tampered_channel()
        channel.sock.sendall(struct.pack(">IB", owner_module.MAX_FRAME_PAYLOAD + 1, 0))
        self.harness.join()
        self.assertEqual(self.harness.results[-1], "frame_invalid")

    def test_replayed_request_identifier_terminates_connection(self):
        client, channel = self.tampered_channel()
        with client._lock:
            channel.send(json.dumps({"id": 1, "op": "status", "args": {}}).encode())
        self.harness.join()
        self.assertEqual(self.harness.results[-1], "request_malformed")

    def test_stalled_partial_frame_is_bounded_by_owner_deadline(self):
        self.server.frame_timeout = 0.2
        _client, channel = self.tampered_channel()
        channel.sock.sendall(struct.pack(">IB", 100, 0) + b"x" * 10)
        for thread in self.harness.threads:
            thread.join(3)
        self.assertEqual(self.harness.results[-1], "deadline_exceeded")


class RegistryOwnerIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "broker"

    def test_owner_refuses_shared_or_inconsistent_identity(self):
        shared = BrokerRegistry(config(self.root))
        self.addCleanup(shared.close)
        with self.assertRaises(BrokerError) as same:
            RegistryOwnerServer(shared, KEY, broker_uid=EUID)
        self.assertEqual(same.exception.code, "registry_owner_shared_identity")
        with self.assertRaises(BrokerError) as custody:
            RegistryOwnerServer(shared, KEY, broker_uid=BROKER_UID)
        self.assertEqual(custody.exception.code, "registry_owner_custody_mismatch")
        with self.assertRaises(BrokerError) as key:
            RegistryOwnerServer(shared, b"short", broker_uid=BROKER_UID)
        self.assertEqual(key.exception.code, "registry_owner_key_invalid")
        with self.assertRaises(BrokerError) as client:
            RegistryOwnerClient(lambda: None, KEY, owner_uid=EUID)
        self.assertEqual(client.exception.code, "registry_owner_shared_identity")

    def test_custody_change_cannot_silently_readopt_shared_identity_ledger(self):
        shared = BrokerRegistry(config(self.root))
        shared.initialize(storage_verified=True, provision=True)
        shared.close()
        split = BrokerRegistry(replace(shared.config, service_uid=BROKER_UID),
                               storage_owner=(EUID, EGID))
        self.addCleanup(split.close)
        with self.assertRaises(BrokerError) as mismatch:
            split.initialize(storage_verified=True)
        self.assertEqual(mismatch.exception.code, "registry_identity_mismatch")

    def test_shared_identity_policy_digest_is_unchanged_by_explicit_default_owner(self):
        selected = config(self.root)
        implicit = BrokerRegistry(selected)
        explicit = BrokerRegistry(selected, storage_owner=(selected.service_uid, selected.service_gid))
        split = BrokerRegistry(selected, storage_owner=(EUID, EGID + 1))
        self.assertEqual(implicit._policy_digest(), explicit._policy_digest())
        self.assertNotEqual(implicit._policy_digest(), split._policy_digest())


if __name__ == "__main__":
    unittest.main()

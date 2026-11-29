from __future__ import annotations

import hashlib
import fcntl
import importlib.metadata
import json
import os
import platform
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from synai.intelligence.worker import SnapshotWorker, _identity
from synai.intelligence.worker_protocol import WorkerError, WorkerProfile, decode, encode
from synai.web.distributed import DistributedError
from tests import test_web_distributed


class FaultWorker(SnapshotWorker):
    def __init__(self, store, mode, profile=None):
        super().__init__(store, profile)
        self.mode = mode

    def _launch(self, channel, lease):
        fixture = Path(__file__).parent / "fixtures" / "index_worker_fault.py"
        return subprocess.Popen(
            [self._executable, "-I", "-S", "-B", str(fixture.resolve()), str(channel.fileno()),
             str(os.getpid()), json.dumps(self.profile.to_dict()), self._site_packages, self.mode],
            pass_fds=(channel.fileno(), lease), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd="/", env={"LANG": "C.UTF-8"}, start_new_session=True,
        )


class IndexWorkerTests(unittest.TestCase):
    def setUp(self):
        # Reuse only the existing authorized pairing/snapshot fixture, not its tests.
        self.foundation = test_web_distributed.DistributedFoundationTests()
        self.foundation.setUp()
        self.addCleanup(self.foundation.doCleanups)
        self.store = self.foundation.snapshots
        self.data = b"def greet(name):\n    return name\n\ndef test_greet():\n    return greet('hi')\n"
        self.status = self.snapshot({"src/safe.py": self.data})
        self.ids = (
            str(self.status["project_id"]), str(self.status["snapshot_id"]),
            str(self.status["manifest_digest"]),
        )

    def snapshot(self, files):
        entries = [
            {"path": path, "file_type": "regular", "size_bytes": len(data),
             "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in sorted(files.items())
        ]
        upload = self.store.begin(
            self.foundation.principal, str(self.foundation.project.project_id),
            str(self.foundation.binding.binding_id), entries,
        )
        for index, (_, data) in enumerate(sorted(files.items())):
            for offset in range(0, len(data), self.store.limits.max_chunk_bytes):
                self.store.accept_chunk(
                    self.foundation.principal, upload["upload_id"], index, offset // self.store.limits.max_chunk_bytes,
                    data[offset:offset + self.store.limits.max_chunk_bytes],
                )
        return self.store.commit(self.foundation.principal, upload["upload_id"])

    def query(self, worker):
        return worker.run(*self.ids, "query", {"operation": "find_symbol", "arguments": {"name": "greet"}})

    def assert_reaped(self, worker):
        observed = worker.last_observation
        self.assertTrue(observed["cleanup_complete"])
        self.assertTrue(observed["reaped"])
        self.assertFalse(Path(f"/proc/{observed['identity']['pid']}").exists())

    def test_normal_query_context_expansion_and_no_parent_capture(self):
        with SnapshotWorker(self.store) as worker, mock.patch(
            "synai.web.snapshots._SnapshotRepositoryIndex._capture",
            side_effect=AssertionError("Core must not capture"),
        ), mock.patch("synai.web.snapshots.SnapshotStore._read_private_file",
                      side_effect=AssertionError("Core must not read source")):
            result = self.query(worker)
            self.assertEqual(result["result"]["results"][0]["name"], "greet")
            self.assertEqual(result["authority"]["snapshot_id"], self.ids[1])
            context = worker.run(*self.ids, "context", {
                "task": "Inspect greet in src/safe.py", "budget": 8000,
                "previously_modified_files": ["src/safe.py"],
            })
            self.assertTrue(any(item["path"] == "src/safe.py" for item in context["result"]["items"]))
            expanded = worker.run(*self.ids, "expand", {
                "package": context, "request": {"target": "file", "query": "src/safe.py"},
            })
            self.assertEqual(expanded["authority"], context["authority"])
            self.assertEqual(worker.run(*self.ids, "verify", {})["result"]["verified_files"], 1)
            self.assertEqual(worker.last_observation["seccomp"], 2)
            self.assert_reaped(worker)

    def test_maximum_snapshot_500_files_64_mib(self):
        with self.store.database.connect() as connection:
            connection.execute("CREATE TABLE worker_fixture_padding (value BLOB)")
            connection.execute("INSERT INTO worker_fixture_padding VALUES (zeroblob(2097152))")
            schema = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'snapshot_view_staging'",
            ).fetchone()[0]
            connection.execute("ALTER TABLE snapshot_view_staging RENAME TO worker_old_staging")
            connection.execute(schema)
            connection.execute("DROP TABLE worker_old_staging")
            root_page = connection.execute(
                "SELECT rootpage FROM sqlite_master WHERE name = 'snapshot_view_staging'",
            ).fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
            self.assertGreater((root_page - 1) * page_size, 1024 * 1024)
        files = {f"f{i:03}.txt": b"x" * (1024 * 1024) for i in range(64)}
        files.update({f"f{i:03}.txt": b"" for i in range(64, 500)})
        status = self.snapshot(files)
        with SnapshotWorker(self.store) as worker:
            output = worker.run(
                str(status["project_id"]), str(status["snapshot_id"]), str(status["manifest_digest"]),
                "query", {"operation": "get_project_structure", "arguments": {}},
            )
            self.assertEqual(output["result"]["index"]["indexed_bytes"], 64 * 1024 * 1024)
            self.assertEqual(output["result"]["index"]["indexed_files"], 500)
            self.assertTrue(output["result"]["index"]["scan_complete"])
            self.assertLess(worker.last_observation["usage"]["peak_rss_kib"] * 1024, worker.profile.address_space_bytes)
            self.assertLess(worker.last_observation["usage"]["cpu_seconds"], worker.profile.cpu_seconds)
            print("500-file/64-MiB worker observation:", json.dumps(worker.last_observation, sort_keys=True))
            self.assert_reaped(worker)

    def test_deep_syntax_long_identifiers_and_token_flood(self):
        for text, reason in (
            ("x = " + "(" * 10000 + "1" + ")" * 10000, None),
            ("a" * 10000 + "=1\n", "maximum_snapshot_identifier_length"),
            ("x=1\n" * 80000, "maximum_snapshot_syntax_tokens"),
        ):
            with self.subTest(reason=reason):
                status = self.snapshot({"deep.py": text.encode()})
                with SnapshotWorker(self.store) as worker:
                    result = worker.run(
                        str(status["project_id"]), str(status["snapshot_id"]), str(status["manifest_digest"]),
                        "query", {"operation": "get_diagnostics", "arguments": {}},
                    )["result"]
                    if reason:
                        self.assertIn(reason, result["truncation_reasons"])
                    else:
                        self.assertEqual(result["results"][0]["kind"], "python_syntax_error")
                    self.assert_reaped(worker)

    def test_preemptive_blocked_parser_capture_and_filesystem_timeout(self):
        os.mkfifo(self.store.database.storage.root / "blocked-source", 0o600)
        for mode in ("parser", "capture", "blocked_read"):
            with self.subTest(mode=mode), FaultWorker(
                self.store, mode, replace(WorkerProfile(), wall_seconds=1.0),
            ) as worker:
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
                self.assertEqual(error.exception.code, "worker_timeout")
                self.assertEqual(worker.last_observation["returncode"], -signal.SIGKILL)
                self.assertLess(worker.last_observation["elapsed_seconds"], 3)
                self.assertEqual((self.store.database.storage.root / "phase").read_text(), mode)
                self.assert_reaped(worker)

    def test_cpu_and_memory_enforcement(self):
        with FaultWorker(self.store, "cpu", replace(WorkerProfile(), cpu_seconds=1, wall_seconds=6)) as worker:
            with self.assertRaises(WorkerError):
                self.query(worker)
            self.assertEqual(worker.last_observation["returncode"], -signal.SIGKILL)
            self.assertLess(worker.last_observation["elapsed_seconds"], 6)
            self.assert_reaped(worker)
        with FaultWorker(self.store, "memory", replace(WorkerProfile(), address_space_bytes=256 * 1024 * 1024)) as worker:
            with self.assertRaises(WorkerError) as error:
                self.query(worker)
            self.assertEqual(error.exception.code, "memory_exhausted")
            self.assert_reaped(worker)

    def test_cancellation_repeated_and_shutdown_during_capture_and_parser(self):
        for mode in ("capture", "parser"):
            for shutdown in (False, True):
                with self.subTest(mode=mode, shutdown=shutdown):
                    phase = self.store.database.storage.root / "phase"
                    phase.unlink(missing_ok=True)
                    worker = FaultWorker(self.store, mode)
                    self.addCleanup(worker.close)
                    cancellation = threading.Event()
                    errors = []

                    def run():
                        try:
                            worker.run(*self.ids, "verify", {}, cancellation=cancellation)
                        except WorkerError as exc:
                            errors.append(exc.code)

                    thread = threading.Thread(target=run)
                    thread.start()
                    deadline = time.monotonic() + 5
                    while not phase.exists() and thread.is_alive() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(phase.exists())
                    if shutdown:
                        worker.close()
                        worker.close()
                    else:
                        cancellation.set()
                        cancellation.set()
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(errors, ["worker_cancelled"])
                    self.assertEqual(worker.last_observation["returncode"], -signal.SIGKILL)
                    self.assert_reaped(worker)

    def test_crash_signal_exit_and_invalid_ipc(self):
        for mode, expected in (
            ("crash", "ipc_truncated"), ("signal", "ipc_truncated"), ("exit", "ipc_truncated"),
            ("oversize", "ipc_size"), ("truncated", "ipc_truncated"), ("malformed", "invalid_ipc"),
            ("unexpected", "invalid_ipc"), ("trailing", "invalid_ipc"), ("wrong_provenance", "invalid_ipc"),
            ("wrongpath", "invalid_ipc"),
        ):
            with self.subTest(mode=mode), FaultWorker(self.store, mode) as worker:
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
                self.assertEqual(error.exception.code, expected)
                self.assert_reaped(worker)

    def test_fork_exec_and_descendant_escape_are_denied(self):
        with FaultWorker(self.store, "fork") as worker:
            self.query(worker)
            self.assertEqual((self.store.database.storage.root / "phase").read_text(), "denied")
            self.assert_reaped(worker)

    def test_invalid_inputs_and_snapshot_authority_refuse_before_launch(self):
        with SnapshotWorker(self.store) as worker, mock.patch.object(worker, "_launch") as launch:
            for kind, payload in (
                ("query", {"operation": "search_code", "arguments": {"query": "x", "path": "/etc/passwd"}}),
                ("context", {"task": "x", "previously_modified_files": ["../x"]}),
                ("context", {"task": "x" * 16385}), ("verify", {"code": "print(1)"}),
                ("expand", {"package": {}, "request": {"target": "file", "query": "/etc/passwd"}}),
            ):
                with self.subTest(kind=kind), self.assertRaises(WorkerError):
                    worker.run(*self.ids, kind, payload)
            with self.assertRaises(WorkerError):
                worker.run(self.ids[0], self.ids[1], "0" * 64, "verify", {})
            with self.assertRaises(DistributedError):
                worker.run("0" * 32, self.ids[1], self.ids[2], "verify", {})
            launch.assert_not_called()

    def test_changed_missing_replaced_objects_and_view_identity(self):
        # Sealed-path mutation is forbidden by the command sandbox. Inject the
        # observations inside the child rather than changing fixture permissions.
        for mode in ("changed_object", "missing_object", "replaced_view"):
            with self.subTest(mode=mode), FaultWorker(self.store, mode) as worker:
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
                self.assertEqual(error.exception.code, "snapshot_integrity_error")
                self.assert_reaped(worker)

    def test_snapshot_expiry_and_binding_revocation(self):
        with self.store.database.connect() as connection:
            connection.execute("UPDATE immutable_snapshots SET expires_at = 1 WHERE snapshot_id = ?", (self.ids[1],))
        with SnapshotWorker(self.store) as worker, self.assertRaises(DistributedError):
            self.query(worker)
        with self.store.database.connect() as connection:
            connection.execute("UPDATE immutable_snapshots SET expires_at = ? WHERE snapshot_id = ?",
                               (int(time.time()) + 3600, self.ids[1]))
        self.store.registry.revoke_binding(self.ids[0], str(self.foundation.binding.binding_id))
        with SnapshotWorker(self.store) as worker, self.assertRaises(DistributedError):
            self.query(worker)

    def test_sequential_requests_and_cross_instance_limit_without_fd_leaks(self):
        before = len(os.listdir("/proc/self/fd"))
        with SnapshotWorker(self.store) as worker:
            for _ in range(12):
                self.query(worker)
                self.assert_reaped(worker)
            lease = worker._lease()
            try:
                with SnapshotWorker(self.store) as other, self.assertRaises(WorkerError) as error:
                    self.query(other)
                self.assertEqual(error.exception.code, "worker_busy")
            finally:
                os.close(lease)
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def test_restart_unresolved_identity_and_corrupt_state_fail_closed(self):
        with SnapshotWorker(self.store) as worker:
            lease = worker._lease()
            worker._record(lease, "running", _identity(os.getpid()))
            os.close(lease)
            with self.assertRaises(WorkerError) as error:
                self.query(worker)
            self.assertEqual(error.exception.code, "worker_recovery_unresolved")
        path = self.store.database.directory / "index-worker.lease"
        path.write_bytes(b"{")
        with SnapshotWorker(self.store) as worker, self.assertRaises(WorkerError):
            self.query(worker)
        path.write_bytes(json.dumps({"version": 1, "state": "running", "identity": {
            "pid": 2147483647, "start_ticks": 1, "boot_id": "old", "pid_namespace": 1,
        }}).encode())
        with SnapshotWorker(self.store) as worker:
            self.query(worker)
            self.assert_reaped(worker)

    def test_required_controls_and_output_limit_fail_closed(self):
        with SnapshotWorker(self.store) as worker, mock.patch.object(
            worker, "_verify_limits", side_effect=WorkerError("worker_limits_unenforced"),
        ), self.assertRaises(WorkerError) as error:
            self.query(worker)
        self.assertEqual(error.exception.code, "worker_limits_unenforced")
        self.assert_reaped(worker)
        with SnapshotWorker(self.store, replace(WorkerProfile(), response_bytes=1024)) as worker:
            with self.assertRaises(WorkerError) as error:
                worker.run(*self.ids, "context", {"task": "Inspect greet"})
            self.assertEqual(error.exception.code, "ipc_size")
            self.assert_reaped(worker)
        with self.assertRaises(WorkerError):
            WorkerProfile(cpu_seconds=0).validate()
        with self.assertRaises(WorkerError):
            decode(b'{"ok":true,"ok":false}')

    def test_startup_deadline_and_precancelled_request(self):
        with FaultWorker(self.store, "startup", replace(WorkerProfile(), startup_seconds=0.3)) as worker:
            with self.assertRaises(WorkerError) as error:
                self.query(worker)
            self.assertEqual(error.exception.code, "worker_timeout")
            self.assertEqual(worker.last_observation["returncode"], -signal.SIGKILL)
            self.assert_reaped(worker)
        cancellation = threading.Event()
        cancellation.set()
        with SnapshotWorker(self.store) as worker, mock.patch.object(worker, "_launch") as launch:
            with self.assertRaises(WorkerError):
                worker.run(*self.ids, "verify", {}, cancellation=cancellation)
            launch.assert_not_called()

    def test_cancellation_and_owner_revocation_during_intent_prevent_launch(self):
        for reason in ("cancelled", "owner_stale"):
            with self.subTest(reason=reason), SnapshotWorker(self.store) as worker:
                cancellation = threading.Event()
                revoked = [False]
                record = worker._record

                def persist_intent(fd, state, identity):
                    record(fd, state, identity)
                    if state == "intent":
                        if reason == "cancelled":
                            cancellation.set()
                        else:
                            revoked[0] = True

                def guard():
                    if revoked[0]:
                        raise DistributedError("task_owner_stale", "Task ownership expired.", 409)

                with mock.patch.object(worker, "_record", side_effect=persist_intent), \
                        mock.patch.object(worker, "_launch", side_effect=AssertionError("unexpected launch")) as launch:
                    with self.assertRaises((WorkerError, DistributedError)) as refused:
                        worker.run(
                            *self.ids, "verify", {}, cancellation=cancellation,
                            custody=("a" * 32, "b" * 32, 1), custody_guard=guard,
                        )
                self.assertEqual(refused.exception.code, "worker_cancelled" if reason == "cancelled" else "task_owner_stale")
                launch.assert_not_called()

    def test_revocation_during_worker_access(self):
        with FaultWorker(self.store, "revoke") as worker:
            with self.assertRaises(WorkerError) as error:
                self.query(worker)
            self.assertEqual(error.exception.code, "binding_stale")
            self.assert_reaped(worker)

    def test_parent_death_terminates_child_and_restart_never_replays(self):
        fixture = Path(__file__).parent / "fixtures" / "index_supervisor_fault.py"
        diagnostics = open(Path(self.foundation.temp.name) / "supervisor-stderr", "w+b")
        self.addCleanup(diagnostics.close)
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", str(fixture.resolve()),
             str(self.store.database.storage.root), *self.ids],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=diagnostics,
        )

        def diagnosis():
            # pread leaves the offset shared with the supervisor's stderr intact.
            size = os.fstat(diagnostics.fileno()).st_size
            tail = os.pread(diagnostics.fileno(), 4096, max(0, size - 4096))
            return f"supervisor returncode={process.poll()} stderr tail:\n" + tail.decode(errors="replace")

        pidfd = None
        try:
            phase = self.store.database.storage.root / "phase"
            deadline = time.monotonic() + 5
            while not phase.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            if not phase.exists():
                self.fail(diagnosis())
            state = decode((self.store.database.directory / "index-worker.lease").read_bytes())
            self.assertEqual(state["state"], "running")
            pidfd = os.pidfd_open(state["identity"]["pid"])
            process.kill()
            process.wait(timeout=3)
            poller = select.poll()
            poller.register(pidfd, select.POLLIN)
            self.assertTrue(poller.poll(3000), "parent-death SIGKILL did not terminate worker")
            with SnapshotWorker(self.store) as worker:
                try:
                    self.query(worker)
                except WorkerError as exc:
                    # A zombie not yet collected by the external reaper remains
                    # unresolved; do not fabricate reaping evidence on restart.
                    self.assertEqual(exc.code, "worker_recovery_unresolved")
                else:
                    self.assert_reaped(worker)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
            if pidfd is not None:
                os.close(pidfd)

    def test_expansion_rejects_tampering_relabeling_and_new_session(self):
        with SnapshotWorker(self.store) as worker:
            context = worker.run(*self.ids, "context", {"task": "Inspect greet"})
            payload = {"package": context, "request": {"target": "file", "query": "src/safe.py"}}
            with SnapshotWorker(self.store) as other, self.assertRaises(WorkerError) as error:
                other.run(*self.ids, "expand", payload)
            self.assertEqual(error.exception.code, "context_provenance_mismatch")
            for mutation in ("content", "authority"):
                altered = json.loads(json.dumps(context))
                if mutation == "content":
                    altered["result"]["items"][0]["content"] = "invented"
                else:
                    altered["authority"]["snapshot_id"] = "0" * 32
                with self.assertRaises(WorkerError) as error:
                    worker.run(*self.ids, "expand", {**payload, "package": altered})
                self.assertEqual(error.exception.code, "context_provenance_mismatch")
            worker.run(*self.ids, "expand", payload)

    def test_final_validation_and_persistence_cancellation_refuse_success(self):
        for boundary in ("authority", "persistence", "deadline"):
            with self.subTest(boundary=boundary), SnapshotWorker(
                self.store, replace(WorkerProfile(), wall_seconds=1),
            ) as worker:
                cancellation = threading.Event()
                check = worker._check_authority
                record = worker._record
                calls = 0

                def final_check(binding):
                    nonlocal calls
                    calls += 1
                    check(binding)
                    if calls == 2:
                        if boundary == "authority":
                            cancellation.set()
                        elif boundary == "deadline":
                            time.sleep(worker.profile.wall_seconds)

                def final_record(fd, state, identity):
                    record(fd, state, identity)
                    if state == "complete" and boundary == "persistence":
                        cancellation.set()

                with mock.patch.object(worker, "_check_authority", side_effect=final_check), \
                        mock.patch.object(worker, "_record", side_effect=final_record):
                    with self.assertRaises(WorkerError) as error:
                        worker.run(*self.ids, "verify", {}, cancellation=cancellation)
                self.assertEqual(error.exception.code, "worker_timeout" if boundary == "deadline" else "worker_cancelled")
                self.assert_reaped(worker)

    def test_unresolved_cleanup_retains_ownership_until_repeated_close_reaps(self):
        worker = FaultWorker(self.store, "capture", replace(WorkerProfile(), wall_seconds=1))
        launch = worker._launch
        owned = []

        def unresolved_launch(channel, lease):
            process = launch(channel, lease)
            owned.append((process, process.poll, process.wait))
            process.poll = mock.Mock(return_value=None)
            process.wait = mock.Mock(side_effect=subprocess.TimeoutExpired("fixture", 0))
            return process

        try:
            with mock.patch.object(worker, "_launch", side_effect=unresolved_launch):
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
            self.assertEqual(error.exception.code, "worker_cleanup_unresolved")
            self.assertIsNotNone(worker._unresolved)
            self.assertFalse(worker.last_observation["cleanup_complete"])
            for _ in range(2):
                with self.assertRaises(WorkerError) as error:
                    worker.close()
                self.assertEqual(error.exception.code, "worker_cleanup_unresolved")
        finally:
            if owned:
                process, poll, wait = owned[0]
                process.poll, process.wait = poll, wait
            worker.close()
        self.assertIsNone(worker._unresolved)
        self.assert_reaped(worker)

    def test_signal_failure_reports_unresolved_worker_custody(self):
        worker = FaultWorker(self.store, "capture", replace(WorkerProfile(), wall_seconds=1))
        try:
            with mock.patch("synai.intelligence.worker.signal.pidfd_send_signal", side_effect=OSError("signal failure")):
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
            self.assertEqual(error.exception.code, "worker_cleanup_unresolved")
            self.assertIsNotNone(worker._unresolved)
            self.assertFalse(worker.last_observation["cleanup_complete"])
        finally:
            worker.close()
        self.assert_reaped(worker)

    def test_descriptor_close_failure_does_not_hide_unresolved_custody(self):
        worker = FaultWorker(self.store, "capture", replace(WorkerProfile(), wall_seconds=1))
        close = socket.socket.close
        calls = 0

        def faulty_close(channel):
            nonlocal calls
            calls += 1
            close(channel)
            if calls == 2:
                raise OSError("close failure")

        try:
            with mock.patch("synai.intelligence.worker.signal.pidfd_send_signal", side_effect=OSError("signal failure")), \
                    mock.patch.object(socket.socket, "close", faulty_close):
                with self.assertRaises(WorkerError) as error:
                    self.query(worker)
            self.assertEqual(error.exception.code, "worker_cleanup_unresolved")
            self.assertIsNotNone(worker._unresolved)
            self.assertFalse(worker.last_observation["cleanup_complete"])
        finally:
            worker.close()
        self.assert_reaped(worker)

    def test_shutdown_never_reuses_a_descriptor_consumed_before_close_error(self):
        worker = SnapshotWorker(self.store)
        directory = self.store.database.directory
        lease = os.open(directory / "test-worker-lease", os.O_RDWR | os.O_CREAT, 0o600)
        victim_path = directory / "test-fd-reuse-victim"
        victim_path.write_text("unchanged", encoding="utf-8")
        victim = os.open(victim_path, os.O_RDWR)
        process = mock.Mock(returncode=0)
        process.poll.return_value = 0
        worker._unresolved = (process, None, lease, None, None)
        close = os.close

        def consume_then_fail(fd):
            close(fd)
            if fd == lease:
                os.dup2(victim, lease)
                raise OSError("close consumed descriptor")

        try:
            with mock.patch("synai.intelligence.worker.os.close", side_effect=consume_then_fail):
                with self.assertRaisesRegex(OSError, "close consumed"):
                    worker.close()
            worker.close()
            self.assertEqual(victim_path.read_text(encoding="utf-8"), "unchanged")
        finally:
            worker._unresolved = None
            try:
                close(lease)
            except OSError:
                pass
            close(victim)

    def test_native_creation_and_alternate_abi_denial(self):
        with FaultWorker(self.store, "native_creation") as worker:
            self.query(worker)
            self.assert_reaped(worker)
        if platform.machine() == "x86_64":
            with FaultWorker(self.store, "x32") as worker:
                with self.assertRaises(WorkerError):
                    self.query(worker)
                self.assertEqual(worker.last_observation["returncode"], -signal.SIGSYS)
                self.assert_reaped(worker)

    def test_requested_budget_enforced_on_response(self):
        with FaultWorker(self.store, "overbudget") as worker, self.assertRaises(WorkerError) as error:
            worker.run(*self.ids, "context", {"task": "Inspect greet", "budget": 1000})
        self.assertEqual(error.exception.code, "invalid_ipc")

    def test_failed_final_authority_and_hash_cancellation_preserve_issued_context(self):
        with SnapshotWorker(self.store) as worker:
            context = worker.run(*self.ids, "context", {"task": "Inspect greet"})
            payload = {"package": context, "request": {"target": "file", "query": "src/safe.py"}}
            check = worker._check_authority
            calls = 0

            def fail_final(binding):
                nonlocal calls
                calls += 1
                check(binding)
                if calls == 2:
                    raise WorkerError("snapshot_expired")

            with mock.patch.object(worker, "_check_authority", side_effect=fail_final):
                with self.assertRaises(WorkerError):
                    worker.run(*self.ids, "context", {"task": "Inspect test_greet"})
            self.assertEqual(worker._context_digest, hashlib.sha256(encode(context, worker.profile.response_bytes)).hexdigest())
            cancellation = threading.Event()

            def cancel_digest(value, maximum):
                frame = encode(value, maximum)
                if isinstance(value, dict) and set(value) == {"version", "authority", "kind", "result"}:
                    cancellation.set()
                return frame

            with mock.patch("synai.intelligence.worker.encode", side_effect=cancel_digest):
                with self.assertRaises(WorkerError) as error:
                    worker.run(*self.ids, "context", {"task": "Inspect test_greet"}, cancellation=cancellation)
            self.assertEqual(error.exception.code, "worker_cancelled")
            worker.run(*self.ids, "expand", payload)
            newer = worker.run(*self.ids, "context", {"task": "Inspect test_greet"})
            self.assertNotEqual(newer, context)
            with self.assertRaises(WorkerError) as error:
                worker.run(*self.ids, "expand", payload)
            self.assertEqual(error.exception.code, "context_provenance_mismatch")

    def test_expansion_output_preserves_budget_and_reserve(self):
        for mode in ("expansion_budget", "expansion_reserve"):
            with self.subTest(mode=mode), FaultWorker(self.store, mode) as worker:
                context = worker.run(*self.ids, "context", {"task": "Inspect greet"})
                with self.assertRaises(WorkerError) as error:
                    worker.run(*self.ids, "expand", {
                        "package": context, "request": {"target": "file", "query": "src/safe.py"},
                    })
                self.assertEqual(error.exception.code, "invalid_ipc")

    def test_high_numbered_parent_ipc_descriptors(self):
        socketpair = socket.socketpair

        def high_socketpair():
            originals = socketpair()
            result = []
            try:
                for channel in originals:
                    duplicate = fcntl.fcntl(channel.fileno(), fcntl.F_DUPFD_CLOEXEC, 1100)
                    result.append(socket.socket(fileno=duplicate))
                return tuple(result)
            except BaseException:
                for channel in result:
                    channel.close()
                raise
            finally:
                for channel in originals:
                    channel.close()

        with SnapshotWorker(self.store) as worker, mock.patch(
            "synai.intelligence.worker.socket.socketpair", side_effect=high_socketpair,
        ):
            self.query(worker)
            self.assert_reaped(worker)

    def test_uninstalled_metadata_cannot_select_worker_entry(self):
        rogue = Path(self.foundation.temp.name) / "rogue"
        metadata = rogue / "synai.egg-info"
        metadata.mkdir(parents=True)
        (metadata / "PKG-INFO").write_text("Metadata-Version: 2.1\nName: synai\nVersion: 99\n")
        entry = rogue / "synai" / "intelligence" / "worker_entry.py"
        entry.parent.mkdir(parents=True)
        entry.write_text("raise RuntimeError('uninstalled worker selected')\n")
        with mock.patch.object(sys, "path", [str(rogue), *sys.path]):
            self.assertEqual(importlib.metadata.distribution("synai").version, "99")
            with SnapshotWorker(self.store) as worker:
                self.query(worker)
                self.assert_reaped(worker)

    def test_unsafe_or_changed_installation_identity_fails_closed(self):
        root = Path(self.foundation.temp.name) / "installation"
        root.mkdir()
        executable = root / "python3.12"
        executable.write_bytes(b"#!/bin/false\n")
        # Models the expected runner toolcache mode after `chmod -R 777 /opt`.
        executable.chmod(0o777)
        link = root / "python"
        link.symlink_to(executable)
        for candidate in (executable, link, root):
            with self.subTest(candidate=candidate.name), \
                    mock.patch.object(sys, "executable", str(candidate)), \
                    self.assertRaises(WorkerError) as error:
                SnapshotWorker(self.store)
            self.assertEqual(error.exception.code, "worker_installation_unsafe")
        executable.chmod(0o755)
        SnapshotWorker._file_identity(executable)
        self.assertNotEqual(os.getuid(), 0, "worker tests must run unprivileged")
        with mock.patch("os.getuid", return_value=os.getuid() + 1), self.assertRaises(WorkerError) as error:
            SnapshotWorker._file_identity(executable)
        self.assertEqual(error.exception.code, "worker_installation_unsafe")
        with SnapshotWorker(self.store) as worker:
            original = worker._entry, worker._entry_identity
            entry = root / "worker_entry.py"
            entry.write_text("pass\n")
            entry.chmod(0o644)
            worker._entry, worker._entry_identity = entry, worker._file_identity(entry)
            for mutate, code in (
                (lambda: entry.write_text("raise SystemExit(0)\n"), "worker_installation_changed"),
                (lambda: entry.chmod(0o666), "worker_installation_unsafe"),
            ):
                mutate()
                with self.subTest(code=code), mock.patch("subprocess.Popen") as popen, \
                        self.assertRaises(WorkerError) as error:
                    self.query(worker)
                self.assertEqual(error.exception.code, code)
                popen.assert_not_called()
            worker._entry, worker._entry_identity = original
            self.assertEqual(self.query(worker)["result"]["results"][0]["name"], "greet")
            self.assert_reaped(worker)


if __name__ == "__main__":
    unittest.main()

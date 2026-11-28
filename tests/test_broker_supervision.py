import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from synai.broker import supervision
from synai.broker.protocol import BrokerError
from synai.broker.filesystem import Directory
from synai.broker.supervision import JOURNAL, WorkerIdentity, WorkerSupervisor


PYTHON = sys.executable
ROOT = Path(__file__).resolve().parents[1]
CRASHING_SUPERVISOR = """
import json, os, signal, sys
from pathlib import Path
from synai.broker.filesystem import Directory
from synai.broker.supervision import WorkerSupervisor
supervisor = WorkerSupervisor(Directory(Path(sys.argv[1]), private=True))
identity = supervisor.spawn(sys.argv[2], json.loads(sys.argv[3]))
Path(sys.argv[4]).write_text(json.dumps(identity.as_json()))
os.kill(os.getpid(), signal.SIGKILL)
"""


def wait_gone(pid: int, timeout: float = 10.0) -> None:
    try:
        descriptor = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        poller = select.poll()
        poller.register(descriptor, select.POLLIN)
        if not poller.poll(int(timeout * 1000)):
            raise AssertionError("process did not exit")
    finally:
        os.close(descriptor)


def wait_for_file(path: Path, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text():
            return path.read_text()
        time.sleep(0.02)
    raise AssertionError(f"{path} was not written")


def kill_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class SupervisorFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="synai-supervision-"))
        self.state = self.base / "state"
        self.state.mkdir(mode=0o700)
        self.scratch = self.base / "scratch"
        self.scratch.mkdir(mode=0o700)
        self.supervisors: list[WorkerSupervisor] = []
        self.pids: list[int] = []

    def tearDown(self) -> None:
        for pid in self.pids:
            kill_pid(pid)
        for supervisor in self.supervisors:
            supervisor.close()
            supervisor.directory.close()
        shutil.rmtree(self.base, ignore_errors=True)

    def supervisor(self, **options: float) -> WorkerSupervisor:
        # One live instance per journal: release earlier instances' locks first.
        for previous in self.supervisors:
            previous.close()
        instance = WorkerSupervisor(Directory(self.state, private=True), **options)
        self.supervisors.append(instance)
        return instance

    def crash_after_spawn(self, worker_id: str, argv: list[str]) -> WorkerIdentity:
        output = self.scratch / f"{worker_id}.identity"
        subprocess.run(
            [PYTHON, "-B", "-c", CRASHING_SUPERVISOR, str(self.state), worker_id, json.dumps(argv), str(output)],
            cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
        )
        identity = WorkerIdentity.from_json(json.loads(wait_for_file(output)))
        self.pids.append(identity.pid)
        return identity

    def grandchild_worker(self, pid_file: Path) -> list[str]:
        # The direct child exits while a detached grandchild keeps the inherited lease.
        return [PYTHON, "-c", (
            "import os,sys,time\n"
            "pid=os.fork()\n"
            "if pid==0:\n"
            " os.setsid()\n"
            " open(sys.argv[1]+'.tmp','w').write(str(os.getpid()))\n"
            " os.rename(sys.argv[1]+'.tmp',sys.argv[1])\n"
            " time.sleep(60)\n"
            " os._exit(0)\n"
            "while not os.path.exists(sys.argv[1]): time.sleep(0.01)\n"
        ), str(pid_file)]

    def lease_path(self, worker_id: str) -> Path:
        return self.state / f"lease-{worker_id}"


class WorkerSupervisionTests(SupervisorFixture):
    def test_exact_completion_reaps_and_releases_lease(self) -> None:
        supervisor = self.supervisor()
        identity = supervisor.spawn("ok", [PYTHON, "-c", "import os; os.fstat(4)"])
        self.assertEqual(identity.generation, 2)
        result = supervisor.wait("ok", 10)
        self.assertEqual((result.state, result.outcome, result.exit_status), ("released", "completed", 0))
        self.assertFalse(self.lease_path("ok").exists())
        supervisor.spawn("bad", [PYTHON, "-c", "raise SystemExit(7)"])
        result = supervisor.complete("bad", 10)
        self.assertEqual((result.outcome, result.exit_status), ("failed", 7))
        self.assertTrue(supervisor.status()["accepting"])

    def test_timeout_kills_exact_process_and_never_reports_success(self) -> None:
        supervisor = self.supervisor()
        supervisor.spawn("slow", [PYTHON, "-c", "import time; time.sleep(60)"])
        self.assertIsNone(supervisor.wait("slow", 0.05))
        result = supervisor.complete("slow", 0.1)
        self.assertEqual((result.state, result.outcome, result.exit_status), ("released", "timed_out", signal.SIGKILL))
        with self.assertRaises(BrokerError):
            supervisor.wait("slow", 0)

    def test_termination_kills_gated_process_group_holding_lease(self) -> None:
        supervisor = self.supervisor()
        pid_file = self.scratch / "group.pid"
        supervisor.spawn("group", [PYTHON, "-c", (
            "import os,sys,time\n"
            "if os.fork()==0:\n"
            " open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)\n"
            "time.sleep(60)\n"
        ), str(pid_file)])
        grandchild = int(wait_for_file(pid_file))
        self.pids.append(grandchild)
        result = supervisor.terminate("group")
        self.assertEqual((result.state, result.outcome), ("released", "terminated"))
        wait_gone(grandchild)

    def test_worker_does_not_execute_before_identity_is_durable(self) -> None:
        supervisor = self.supervisor()
        marker = self.scratch / "ran"
        original = supervisor._append

        def refuse_started(event: str, *args: object) -> int:
            if event == "started":
                supervisor.failure = "worker_journal_unavailable"
                raise BrokerError("worker_journal_unavailable", "x", 503)
            return original(event, *args)

        with mock.patch.object(supervisor, "_append", side_effect=refuse_started):
            with self.assertRaises(BrokerError) as caught:
                supervisor.spawn("gated", [PYTHON, "-c", "import sys; open(sys.argv[1], 'w')", str(marker)])
        self.assertEqual(caught.exception.code, "worker_startup_failed")
        time.sleep(0.2)
        self.assertFalse(marker.exists())
        with self.assertRaisesRegex(BrokerError, "failed closed"):
            supervisor.spawn("later", [PYTHON, "-c", "pass"])

    def test_descendant_holding_lease_keeps_worker_unresolved_until_proven_released(self) -> None:
        supervisor = self.supervisor()
        pid_file = self.scratch / "holder.pid"
        supervisor.spawn("held", self.grandchild_worker(pid_file))
        holder = int(wait_for_file(pid_file))
        self.pids.append(holder)
        result = supervisor.wait("held", 10)
        self.assertEqual((result.state, result.outcome, result.reason), ("unresolved", "completed", "lease_held"))
        self.assertFalse(supervisor.status()["accepting"])
        with self.assertRaisesRegex(BrokerError, "physically unresolved"):
            supervisor.spawn("next", [PYTHON, "-c", "pass"])
        self.assertEqual(supervisor.resolve("held").state, "unresolved")
        kill_pid(holder)
        wait_gone(holder)
        self.assertEqual(supervisor.resolve("held").state, "released")
        self.assertTrue(supervisor.status()["accepting"])

    def test_long_wait_does_not_block_concurrent_termination(self) -> None:
        import threading
        supervisor = self.supervisor()
        supervisor.spawn("cancel", [PYTHON, "-c", "import time; time.sleep(60)"])
        results: list[object] = []
        waiter = threading.Thread(target=lambda: results.append(supervisor.wait("cancel", 30)))
        waiter.start()
        time.sleep(0.2)
        started = time.monotonic()
        terminated = supervisor.terminate("cancel")
        self.assertLess(time.monotonic() - started, 5)
        waiter.join(10)
        self.assertFalse(waiter.is_alive())
        self.assertEqual((terminated.state, terminated.outcome), ("released", "terminated"))
        self.assertEqual(results[0].outcome, "terminated")

    def test_closed_instance_never_appends_again(self) -> None:
        supervisor = self.supervisor()
        supervisor.close()
        with self.assertRaisesRegex(BrokerError, "failed closed"):
            supervisor.spawn("late", [PYTHON, "-c", "pass"])
        self.assertFalse(supervisor.status()["accepting"])

    def test_second_live_instance_is_refused(self) -> None:
        first = self.supervisor()
        second = WorkerSupervisor(Directory(self.state, private=True))
        self.addCleanup(second.directory.close)
        self.addCleanup(second.close)
        self.assertEqual(second.status()["failure"], "worker_supervisor_busy")
        with self.assertRaisesRegex(BrokerError, "failed closed"):
            second.spawn("w", [PYTHON, "-c", "pass"])
        self.assertTrue(first.status()["accepting"])

    def test_lease_probe_failure_is_unresolved_and_blocks_spawns(self) -> None:
        supervisor = self.supervisor()
        identity = supervisor.spawn("probe", [PYTHON, "-c", "pass"])
        wait_gone(identity.pid)
        lease = self.lease_path("probe")
        lease.unlink()
        lease.mkdir(mode=0o700)
        result = supervisor.wait("probe", 10)
        self.assertEqual((result.state, result.reason), ("unresolved", "lease_probe_failed"))
        with self.assertRaisesRegex(BrokerError, "physically unresolved"):
            supervisor.spawn("next", [PYTHON, "-c", "pass"])

    def test_failed_journal_append_latches_and_leaves_loadable_journal(self) -> None:
        supervisor = self.supervisor()
        supervisor.spawn("io", [PYTHON, "-c", "pass"])
        real_write = os.write

        def failing(descriptor: int, data: bytes) -> int:
            if b'"event":"exited"' in data:
                real_write(descriptor, data[:10])
                raise OSError(28, "No space left on device")
            return real_write(descriptor, data)

        journal = self.state / JOURNAL
        before = journal.read_bytes()
        with mock.patch.object(supervision.os, "write", side_effect=failing):
            result = supervisor.wait("io", 10)
        self.assertEqual((result.state, result.reason), ("unresolved", "journal_unavailable"))
        # The partial record was rolled back and the journal itself refuses further appends.
        self.assertEqual(journal.read_bytes(), before)
        with self.assertRaises(ValueError):
            supervisor.journal.append("unresolved", "io", {"reason": "x"})
        self.assertEqual(journal.read_bytes(), before)
        with self.assertRaisesRegex(BrokerError, "failed closed"):
            supervisor.spawn("next", [PYTHON, "-c", "pass"])
        restarted = self.supervisor()
        self.assertIsNone(restarted.status()["failure"])
        self.assertEqual((restarted.result("io").state, restarted.result("io").outcome),
                         ("released", "interrupted"))

    def test_foreign_reap_yields_unknown_outcome_not_success(self) -> None:
        supervisor = self.supervisor()
        identity = supervisor.spawn("foreign", [PYTHON, "-c", "pass"])
        os.waitpid(identity.pid, 0)
        result = supervisor.wait("foreign", 10)
        self.assertEqual((result.state, result.outcome, result.exit_status), ("released", "unknown", None))

    def test_spawn_validation_and_private_directory(self) -> None:
        supervisor = self.supervisor()
        for worker_id, argv in (("bad/id", [PYTHON]), ("x", ["python"]), ("x", []), ("y", [PYTHON, "a\0b"])):
            with self.assertRaises(ValueError):
                supervisor.spawn(worker_id, argv)
        public = self.base / "public"
        public.mkdir(mode=0o755)
        os.chmod(public, 0o755)
        with self.assertRaises(BrokerError):
            WorkerSupervisor(Directory(public))

    def test_exact_identity_rejects_recycled_or_foreign_identity(self) -> None:
        supervisor = self.supervisor()
        own = WorkerIdentity(os.getpid(), supervision.start_ticks(os.getpid()), supervisor.boot_id,
                             supervisor.pid_namespace, 1)
        pidfd = supervisor._open_exact(own)
        self.assertIsNotNone(pidfd)
        os.close(pidfd)
        for identity in (
            WorkerIdentity(own.pid, own.start_ticks + 1, own.boot_id, own.pid_namespace, 1),
            WorkerIdentity(own.pid, own.start_ticks, "other-boot", own.pid_namespace, 1),
            WorkerIdentity(own.pid, own.start_ticks, own.boot_id, own.pid_namespace + 1, 1),
        ):
            self.assertIsNone(supervisor._open_exact(identity))


class SupervisorRestartTests(SupervisorFixture):
    def test_restart_adopts_exact_live_worker_and_terminates_it(self) -> None:
        identity = self.crash_after_spawn("live", [PYTHON, "-c", "import time; time.sleep(60)"])
        supervisor = self.supervisor()
        self.assertEqual(supervisor.result("live").state, "running")
        self.assertIsNone(supervisor.wait("live", 0.05))
        result = supervisor.terminate("live")
        self.assertEqual((result.state, result.outcome, result.exit_status), ("released", "terminated", None))
        wait_gone(identity.pid)

    def test_restart_after_worker_exit_records_interrupted_release(self) -> None:
        identity = self.crash_after_spawn("done", [PYTHON, "-c", "pass"])
        wait_gone(identity.pid)
        supervisor = self.supervisor()
        result = supervisor.result("done")
        self.assertEqual((result.state, result.outcome), ("released", "interrupted"))
        # Reloading the settled journal is stable and accepting.
        self.assertTrue(self.supervisor().status()["accepting"])

    def test_restart_never_signals_unknown_lease_holder(self) -> None:
        pid_file = self.scratch / "orphan.pid"
        identity = self.crash_after_spawn("orphan", self.grandchild_worker(pid_file))
        holder = int(wait_for_file(pid_file))
        self.pids.append(holder)
        wait_gone(identity.pid)
        supervisor = self.supervisor()
        self.assertEqual((supervisor.result("orphan").state, supervisor.result("orphan").reason),
                         ("unresolved", "lease_held"))
        os.kill(holder, 0)
        with self.assertRaises(BrokerError):
            supervisor.spawn("next", [PYTHON, "-c", "pass"])
        restarted = self.supervisor()
        self.assertEqual(restarted.result("orphan").state, "unresolved")
        kill_pid(holder)
        wait_gone(holder)
        self.assertEqual(restarted.resolve("orphan").state, "released")
        self.assertTrue(restarted.status()["accepting"])

    def test_crash_before_gate_opens_never_runs_worker(self) -> None:
        supervisor = self.supervisor()
        marker = self.scratch / "ran"
        real_write = os.write

        def crash_on_go(descriptor: int, data: bytes) -> int:
            if data == supervision.GO:
                raise KeyboardInterrupt
            return real_write(descriptor, data)

        with mock.patch.object(supervision.os, "write", side_effect=crash_on_go):
            with self.assertRaises(KeyboardInterrupt):
                supervisor.spawn("crash", [PYTHON, "-c", "import sys; open(sys.argv[1], 'w')", str(marker)])
        pid = supervisor.workers["crash"].identity.pid
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 125)
        self.assertFalse(marker.exists())
        result = self.supervisor().result("crash")
        self.assertEqual((result.state, result.outcome), ("released", "gate_not_confirmed"))

    def test_crash_between_intent_and_spawn_is_not_started(self) -> None:
        supervisor = self.supervisor()
        with mock.patch.object(supervision.os, "posix_spawn", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                supervisor.spawn("never", [PYTHON, "-c", "pass"])
        # An interrupted spawn leaves unsettled state, which blocks this instance.
        self.assertFalse(supervisor.status()["accepting"])
        with self.assertRaisesRegex(BrokerError, "physically unresolved"):
            supervisor.spawn("other", [PYTHON, "-c", "pass"])
        self.assertEqual(supervisor.resolve("never").outcome, "not_started")
        self.assertTrue(supervisor.status()["accepting"])
        result = self.supervisor().result("never")
        self.assertEqual((result.state, result.outcome), ("released", "not_started"))

    def test_lease_replacement_or_loss_is_unresolved(self) -> None:
        for worker_id, damage, reason in (("replaced", "replace", "lease_replaced"), ("missing", "remove", "lease_missing")):
            with self.subTest(damage=damage):
                identity = self.crash_after_spawn(worker_id, [PYTHON, "-c", "pass"])
                wait_gone(identity.pid)
                lease = self.lease_path(worker_id)
                lease.unlink()
                if damage == "replace":
                    lease.write_bytes(b"")
                    os.chmod(lease, 0o600)
                result = self.supervisor().result(worker_id)
                self.assertEqual((result.state, result.reason), ("unresolved", reason))
                lease.unlink(missing_ok=True)
                # Later restarts keep refusing: missing lease evidence never becomes release.
                self.assertFalse(self.supervisor().status()["accepting"])
                shutil.rmtree(self.state)
                self.state.mkdir(mode=0o700)

    def test_torn_tail_is_discarded_but_corruption_fails_closed(self) -> None:
        supervisor = self.supervisor()
        supervisor.spawn("first", [PYTHON, "-c", "pass"])
        supervisor.wait("first", 10)
        journal = self.state / JOURNAL
        intact = journal.read_bytes()
        with journal.open("ab") as handle:
            handle.write(b'{"seq": 99, "partial')
        reloaded = self.supervisor()
        self.assertTrue(reloaded.status()["accepting"])
        self.assertTrue(journal.read_bytes().startswith(intact))
        self.assertEqual(reloaded.result("first").state, "released")
        reloaded.spawn("second", [PYTHON, "-c", "pass"])
        reloaded.wait("second", 10)
        data = bytearray(journal.read_bytes())
        data[data.index(b"first")] = ord("F")
        journal.write_bytes(bytes(data))
        corrupt = self.supervisor()
        self.assertEqual(corrupt.status()["failure"], "worker_journal_corrupt")
        self.assertFalse(corrupt.status()["accepting"])
        with self.assertRaisesRegex(BrokerError, "failed closed"):
            corrupt.spawn("third", [PYTHON, "-c", "pass"])

    def test_journal_file_custody_is_checked(self) -> None:
        self.supervisor().close()
        journal = self.state / JOURNAL
        os.chmod(journal, 0o644)
        self.assertEqual(self.supervisor().status()["failure"], "worker_journal_corrupt")


if __name__ == "__main__":
    unittest.main()

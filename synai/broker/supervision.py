"""Crash-surviving physical worker supervision (Class A component, not activated).

Ownership evidence for each worker is kept in a private, hash-chained, fsynced
journal.  The worker is started behind a gate: it cannot execute its program
until the supervisor has durably recorded its exact process identity (PID,
kernel start ticks, boot ID and PID namespace).  A flock()ed lease descriptor
is inherited by the worker; physical release is only accepted when a fresh
open file description of the *same* lease inode can take the exclusive lock,
which the kernel grants only after every process holding the inherited lease
descriptor has closed it (see the scope limits below).  A signal, timeout, missing PID or journal
entry is never treated as proof that work has ended.

Scope of the release proof: the exact direct child plus every descendant that
still holds the inherited lease descriptor.  A descendant that closes inherited
descriptors (``close_fds``), calls ``setsid()`` and keeps running, or a worker
that deliberately unlocks its lease, is *not* covered.  Complete descendant
containment needs a delegated cgroup v2 (``cgroup.kill`` / ``populated 0``),
which is a host/VM-gated capability not provided here.  Only reviewed
Broker-owned workers may be supervised, the supervisor must be the only reaper
of its children (process-group kill relies on the unreaped leader pinning the
group ID), and the journal is integrity-checked but not authenticated against
a same-UID writer.  This component is not activated.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import select
import signal
import stat
import sys
import threading
import time
from dataclasses import dataclass
from functools import wraps
from typing import Any, Callable, Mapping, Sequence, TypeVar

from .protocol import BrokerError
from .filesystem import Directory, open_beneath


JOURNAL = "supervisor.journal"
INSTANCE_LOCK = "supervisor.lock"
MAX_JOURNAL_BYTES = 8 * 1024 * 1024
MAX_RECORD_BYTES = 64 * 1024
GENESIS = "0" * 64
GO = b"G"
GATE_FD = 3
LEASE_FD = 4
_WORKER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# The gate is read before exec; EOF (supervisor gone) or any other byte aborts.
TRAMPOLINE = (
    "import os,sys\n"
    "b=os.read(3,1)\n"
    "os.close(3)\n"
    "if b!=b'G':os._exit(125)\n"
    "os.execv(sys.argv[1],sys.argv[1:])\n"
)


_Method = TypeVar("_Method", bound=Callable[..., Any])


def _serialized(method: _Method) -> _Method:
    @wraps(method)
    def locked(self: WorkerSupervisor, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)
    return locked  # type: ignore[return-value]


def _failure(code: str, message: str) -> BrokerError:
    return BrokerError(code, message, 503)


def boot_id() -> str:
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
        return handle.read(64).strip()


def pid_namespace(pid: int | str = "self") -> int:
    return os.stat(f"/proc/{pid}/ns/pid").st_ino


def start_ticks(pid: int) -> int:
    with open(f"/proc/{pid}/stat", "rb") as handle:
        data = handle.read(4096)
    # Field 22 (starttime); the command name may contain spaces/parentheses.
    return int(data.rsplit(b")", 1)[1].split()[19])


def _inode(descriptor: int) -> tuple[int, int]:
    info = os.fstat(descriptor)
    return info.st_dev, info.st_ino


def _alive(pidfd: int) -> bool:
    try:
        signal.pidfd_send_signal(pidfd, 0)
    except ProcessLookupError:
        return False
    return True


def _exited(pidfd: int, timeout: float) -> bool:
    poller = select.poll()
    poller.register(pidfd, select.POLLIN)
    return bool(poller.poll(max(0, int(timeout * 1000))))


@dataclass(frozen=True)
class WorkerIdentity:
    pid: int
    start_ticks: int
    boot_id: str
    pid_namespace: int
    generation: int

    def as_json(self) -> dict[str, Any]:
        return {
            "pid": self.pid, "start_ticks": self.start_ticks, "boot_id": self.boot_id,
            "pid_namespace": self.pid_namespace, "generation": self.generation,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> WorkerIdentity:
        identity = cls(
            int(value["pid"]), int(value["start_ticks"]), str(value["boot_id"]),
            int(value["pid_namespace"]), int(value["generation"]),
        )
        if identity.pid <= 0 or identity.generation <= 0:
            raise ValueError("identity")
        return identity


@dataclass
class _Worker:
    worker_id: str
    lease: tuple[int, int]
    generation: int
    token: str = ""
    state: str = "intent"
    identity: WorkerIdentity | None = None
    gate_opened: bool = False
    outcome: str | None = None
    exit_status: int | None = None
    reason: str | None = None
    pidfd: int | None = None
    child: bool = False
    pid: int | None = None
    exit_recorded: bool = False
    collected: bool = False
    pending_outcome: str | None = None


@dataclass(frozen=True)
class WorkerResult:
    worker_id: str
    state: str
    outcome: str | None
    exit_status: int | None
    reason: str | None


class _Journal:
    def __init__(self, directory: Directory) -> None:
        self.directory = directory
        self.sequence = 0
        self.digest = GENESIS
        self.broken = False

    def load(self) -> list[dict[str, Any]]:
        try:
            descriptor = self.directory.open(JOURNAL, os.O_RDWR | os.O_NOFOLLOW)
        except FileNotFoundError:
            return []
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != self.directory.owner_uid \
                    or info.st_mode & 0o077 or info.st_size > MAX_JOURNAL_BYTES:
                raise ValueError("journal_file")
            data = os.pread(descriptor, MAX_JOURNAL_BYTES + 1, 0)
            if len(data) != info.st_size:
                raise ValueError("journal_size")
            complete, _, torn = data.rpartition(b"\n")
            records = []
            for line in complete.split(b"\n") if complete else []:
                records.append(self._verify(line))
            if torn:
                # An unterminated tail was never acknowledged as durable.
                os.ftruncate(descriptor, len(complete) + 1 if complete else 0)
                os.fsync(descriptor)
            return records
        finally:
            os.close(descriptor)

    def _verify(self, line: bytes) -> dict[str, Any]:
        if len(line) > MAX_RECORD_BYTES:
            raise ValueError("journal_record")
        record = json.loads(line)
        if not isinstance(record, dict) or set(record) != {"seq", "prev", "event", "worker", "data", "digest"}:
            raise ValueError("journal_record")
        digest = record.pop("digest")
        if record["seq"] != self.sequence + 1 or record["prev"] != self.digest or digest != self._digest(record):
            raise ValueError("journal_chain")
        self.sequence, self.digest = record["seq"], digest
        return record

    @staticmethod
    def _digest(record: Mapping[str, Any]) -> str:
        body = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(body).hexdigest()

    def append(self, event: str, worker: str, data: Mapping[str, Any]) -> int:
        if self.broken:
            raise ValueError("journal_broken")
        record = {"seq": self.sequence + 1, "prev": self.digest, "event": event, "worker": worker, "data": dict(data)}
        digest = self._digest(record)
        line = json.dumps({**record, "digest": digest}, sort_keys=True, separators=(",", ":")).encode() + b"\n"
        if len(line) > MAX_RECORD_BYTES:
            raise ValueError("journal_record")
        try:
            descriptor = self.directory.open(JOURNAL, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
            created = False
        except FileNotFoundError:
            descriptor = self.directory.open(JOURNAL, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL, 0o600)
            created = True
        try:
            size = os.fstat(descriptor).st_size
            if size + len(line) > MAX_JOURNAL_BYTES:
                raise ValueError("journal_full")
            try:
                if os.write(descriptor, line) != len(line):
                    raise OSError("short journal write")
                os.fsync(descriptor)
                if created:
                    os.fsync(self.directory.fd)
            except BaseException:
                # Never append after an unacknowledged record; roll back its bytes.
                self.broken = True
                try:
                    os.ftruncate(descriptor, size)
                    os.fsync(descriptor)
                except OSError:
                    pass
                raise
        finally:
            os.close(descriptor)
        self.sequence, self.digest = record["seq"], digest
        return record["seq"]


class WorkerSupervisor:
    """Supervise exact worker process instances across supervisor restarts."""

    def __init__(self, directory: Directory, *, startup_timeout: float = 5.0,
                 kill_timeout: float = 5.0, interpreter: str = sys.executable) -> None:
        if not directory.private:
            raise _failure("worker_supervisor_unsafe", "Supervisor state must use a private directory.")
        self.directory = directory
        self.startup_timeout = startup_timeout
        self.kill_timeout = kill_timeout
        self.interpreter = interpreter
        self.workers: dict[str, _Worker] = {}
        self.failure: str | None = None
        self._lock = threading.RLock()
        self._instance: int | None = None
        self.journal = _Journal(directory)
        self.boot_id = boot_id()
        self.pid_namespace = pid_namespace()
        try:
            instance = directory.open(INSTANCE_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        except (BrokerError, OSError):
            self.failure = "worker_journal_unavailable"
            return
        try:
            fcntl.flock(instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # Another live (possibly hung) instance still owns this journal.
            os.close(instance)
            self.failure = "worker_supervisor_busy"
            return
        self._instance = instance
        try:
            records = self.journal.load()
            self._replay(records)
        except (ValueError, KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            self.failure = "worker_journal_corrupt"
            return
        except (BrokerError, OSError):
            self.failure = "worker_journal_unavailable"
            return
        try:
            self._append("supervisor_started", "", {"boot_id": self.boot_id, "pid_namespace": self.pid_namespace})
        except BrokerError:
            return
        for worker in list(self.workers.values()):
            if worker.state != "released":
                self._reconcile(worker)

    # -- journal -------------------------------------------------------------

    def _append(self, event: str, worker: str, data: Mapping[str, Any]) -> int:
        if self.failure is not None:
            raise _failure(self.failure, "Worker supervisor journal is not writable.")
        try:
            return self.journal.append(event, worker, data)
        except (BrokerError, OSError, ValueError) as exc:
            self.failure = "worker_journal_unavailable"
            raise _failure(self.failure, "Worker supervisor journal is unavailable.") from exc

    def _replay(self, records: Sequence[dict[str, Any]]) -> None:
        for record in records:
            event, worker_id, data = record["event"], record["worker"], record["data"]
            if event == "supervisor_started":
                continue
            if event == "intent":
                if worker_id in self.workers or not _WORKER_ID.fullmatch(worker_id):
                    raise ValueError("journal_worker")
                lease = data["lease"]
                token = str(data["token_sha256"])
                if len(token) != 64:
                    raise ValueError("journal_token")
                self.workers[worker_id] = _Worker(worker_id, (int(lease[0]), int(lease[1])), record["seq"], token)
                continue
            worker = self.workers[worker_id]
            if worker.state == "released":
                raise ValueError("journal_after_release")
            if event == "started":
                worker.identity = WorkerIdentity.from_json(data)
                if worker.identity.generation != worker.generation:
                    raise ValueError("journal_generation")
                worker.state = "running"
            elif event == "gate_opened":
                worker.gate_opened = True
            elif event in {"adopted", "exited"}:
                if event == "exited":
                    worker.state, worker.outcome, worker.exit_status = "exited", data["outcome"], data.get("status")
                    worker.exit_recorded = True
            elif event == "unresolved":
                worker.reason = str(data["reason"])
            elif event == "released":
                worker.state = "released"
                worker.reason = None
            else:
                raise ValueError("journal_event")

    # -- leases --------------------------------------------------------------

    @staticmethod
    def _lease_name(worker_id: str) -> str:
        return f"lease-{worker_id}"

    def _probe_lease(self, worker: _Worker) -> str:
        """Return released, held, missing or replaced using kernel lock evidence."""
        try:
            descriptor = open_beneath(self.directory.fd, self._lease_name(worker.worker_id),
                                      os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return "missing"
        try:
            # Inode numbers are reused; the random token binds the exact lease file.
            if _inode(descriptor) != worker.lease or hashlib.sha256(os.pread(descriptor, 64, 0)).hexdigest() != worker.token:
                return "replaced"
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "held"
            return "released"
        finally:
            os.close(descriptor)

    def _unresolved(self, worker: _Worker, reason: str) -> None:
        worker.state, worker.reason = "unresolved", reason
        try:
            self._append("unresolved", worker.worker_id, {"reason": reason})
        except BrokerError:
            pass

    def _safe_probe(self, worker: _Worker) -> str:
        try:
            return self._probe_lease(worker)
        except (BrokerError, OSError):
            return "probe_failed"

    def _settle(self, worker: _Worker) -> None:
        """Record release only after exact exit and kernel lease evidence."""
        lease = self._safe_probe(worker)
        if lease != "released":
            self._unresolved(worker, f"lease_{lease}")
            return
        try:
            self._append("released", worker.worker_id, {"outcome": worker.outcome})
        except BrokerError:
            worker.state, worker.reason = "unresolved", "journal_unavailable"
            return
        worker.state, worker.reason = "released", None
        self._close_pidfd(worker)
        try:
            os.unlink(self._lease_name(worker.worker_id), dir_fd=self.directory.fd)
        except OSError:
            # Release is already durable; a leftover lease name only blocks reuse of this ID.
            pass

    def _close_pidfd(self, worker: _Worker) -> None:
        if worker.pidfd is not None:
            os.close(worker.pidfd)
            worker.pidfd = None

    # -- restart reconciliation ----------------------------------------------

    def _open_exact(self, identity: WorkerIdentity) -> int | None:
        if identity.boot_id != self.boot_id or identity.pid_namespace != self.pid_namespace:
            return None
        try:
            pidfd = os.pidfd_open(identity.pid)
        except ProcessLookupError:
            return None
        try:
            ticks = start_ticks(identity.pid)
            # Liveness after reading /proc proves the PID was not recycled in between.
            if ticks == identity.start_ticks and _alive(pidfd):
                return pidfd
        except (OSError, ValueError, IndexError):
            pass
        os.close(pidfd)
        return None

    def _reconcile(self, worker: _Worker) -> None:
        identity = worker.identity
        if identity is not None and identity.boot_id == self.boot_id and identity.pid_namespace != self.pid_namespace:
            # PIDs from another namespace cannot be interpreted; only lease evidence counts.
            identity = None
        pidfd = self._open_exact(identity) if identity is not None else None
        if pidfd is not None:
            worker.pidfd, worker.child, worker.state = pidfd, False, "running"
            worker.reason = None
            try:
                self._append("adopted", worker.worker_id, identity.as_json())
            except BrokerError:
                self._unresolved(worker, "journal_unavailable")
            return
        if not worker.exit_recorded:
            if identity is not None and identity.boot_id != self.boot_id:
                worker.outcome = "interrupted_by_reboot"
            elif worker.gate_opened or worker.state == "running":
                worker.outcome = "interrupted" if worker.gate_opened else "gate_not_confirmed"
            else:
                worker.outcome = "not_started"
        lease = self._safe_probe(worker)
        if lease != "released":
            # Never signal an unidentified holder.
            self._unresolved(worker, f"lease_{lease}")
            return
        if not worker.exit_recorded:
            try:
                self._append("exited", worker.worker_id, {"outcome": worker.outcome, "status": None})
            except BrokerError:
                self._unresolved(worker, "journal_unavailable")
                return
            worker.exit_recorded = True
        worker.state = "exited"
        self._settle(worker)

    # -- lifecycle -----------------------------------------------------------

    def _refuse_if_blocked(self) -> None:
        if self.failure is not None:
            raise _failure(self.failure, "Worker supervisor has failed closed.")
        if any(worker.state not in {"running", "released"} for worker in self.workers.values()):
            raise _failure("worker_supervisor_unresolved", "A supervised worker is physically unresolved.")

    @_serialized
    def spawn(self, worker_id: str, argv: Sequence[str], env: Mapping[str, str] | None = None) -> WorkerIdentity:
        self._refuse_if_blocked()
        if not _WORKER_ID.fullmatch(worker_id) or worker_id in self.workers:
            raise ValueError("worker_id")
        if not argv or not all(isinstance(item, str) and "\0" not in item for item in argv) \
                or not os.path.isabs(argv[0]):
            raise ValueError("argv")
        lease = self.directory.open(self._lease_name(worker_id),
                                    os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        descriptors = [lease]
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            token = os.urandom(32)
            if os.write(lease, token) != len(token):
                raise OSError("short lease write")
            os.fsync(lease)
            os.fsync(self.directory.fd)
            identity_key = _inode(lease)
            generation = self._append("intent", worker_id, {
                "lease": list(identity_key),
                "token_sha256": hashlib.sha256(token).hexdigest(),
                "argv_sha256": hashlib.sha256("\0".join(argv).encode()).hexdigest(),
            })
            worker = _Worker(worker_id, identity_key, generation, hashlib.sha256(token).hexdigest())
            self.workers[worker_id] = worker
            gate_read, gate_write = os.pipe2(os.O_CLOEXEC)
            descriptors += [gate_read, gate_write]
            # Sources above the targets so dup2 always clears close-on-exec.
            high_gate = fcntl.fcntl(gate_read, fcntl.F_DUPFD_CLOEXEC, 10)
            descriptors.append(high_gate)
            high_lease = fcntl.fcntl(lease, fcntl.F_DUPFD_CLOEXEC, 10)
            descriptors.append(high_lease)
            try:
                pid = os.posix_spawn(
                    self.interpreter, [self.interpreter, "-I", "-S", "-c", TRAMPOLINE, *argv],
                    dict(env or {}),
                    file_actions=[
                        (os.POSIX_SPAWN_DUP2, high_gate, GATE_FD),
                        (os.POSIX_SPAWN_DUP2, high_lease, LEASE_FD),
                    ],
                    setsid=True,
                )
            except OSError:
                # Nothing inherited the lease; our own lock still proves the state.
                worker.outcome = "spawn_failed"
                self._exit_record(worker)
                for descriptor in (gate_read, high_gate, high_lease, lease):
                    os.close(descriptor)
                    descriptors.remove(descriptor)
                self._settle(worker)
                raise
            worker.child, worker.pid = True, pid
            for descriptor in (gate_read, high_gate, high_lease, lease):
                os.close(descriptor)
                descriptors.remove(descriptor)
            self._start(worker, pid, gate_write)
            assert worker.identity is not None
            return worker.identity
        finally:
            for descriptor in descriptors:
                os.close(descriptor)

    def _start(self, worker: _Worker, pid: int, gate: int) -> None:
        deadline = time.monotonic() + self.startup_timeout
        try:
            worker.pidfd = os.pidfd_open(pid)
        except OSError:
            # Unreaped child PID cannot be reused, so PID-based kill/reap is exact here.
            os.kill(pid, signal.SIGKILL)
            _, status = os.waitpid(pid, 0)
            worker.outcome, worker.exit_status = "startup_failed", status
            self._exit_record(worker)
            self._settle(worker)
            raise _failure("worker_startup_failed", "Worker process identity was unavailable.")
        try:
            identity = WorkerIdentity(pid, start_ticks(pid), self.boot_id, pid_namespace(pid), worker.generation)
            if time.monotonic() > deadline:
                raise TimeoutError
            self._append("started", worker.worker_id, identity.as_json())
            worker.identity, worker.state = identity, "running"
        except (OSError, ValueError, IndexError, BrokerError, TimeoutError) as exc:
            # The gated child cannot have executed the worker program.
            self._kill_and_reap(worker, "startup_failed")
            raise _failure("worker_startup_failed", "Worker startup could not be recorded.") from exc
        try:
            opened = os.write(gate, GO) == 1
        except OSError:
            opened = False
        if not opened:
            self._kill_and_reap(worker, "startup_failed")
            raise _failure("worker_startup_failed", "Worker gate could not be opened.")
        worker.gate_opened = True
        try:
            self._append("gate_opened", worker.worker_id, {})
        except BrokerError:
            self._kill_and_reap(worker, "journal_unavailable")
            raise

    def _exit_record(self, worker: _Worker) -> None:
        worker.state = "exited"
        try:
            self._append("exited", worker.worker_id, {"outcome": worker.outcome, "status": worker.exit_status})
            worker.exit_recorded = True
        except BrokerError:
            pass

    def _collect(self, worker: _Worker, default: str) -> None:
        assert worker.pidfd is not None
        worker.collected = True
        if worker.child:
            try:
                result = os.waitid(os.P_PIDFD, worker.pidfd, os.WEXITED)
            except OSError:
                result = None
            if result is None:
                # The pidfd proved exit, but another reaper consumed the status.
                worker.exit_status = None
                worker.outcome = "unknown" if default == "exited" else default
                self._exit_record(worker)
                return
            worker.exit_status = result.si_status
            if default == "exited":
                if result.si_code == os.CLD_EXITED:
                    default = "completed" if result.si_status == 0 else "failed"
                else:
                    default = "signalled"
        else:
            # An adopted, reparented worker's exit status is not observable here.
            worker.exit_status = None
            if default == "exited":
                default = "unknown"
        worker.outcome = default
        self._exit_record(worker)

    def _kill_and_reap(self, worker: _Worker, outcome: str) -> None:
        assert worker.pidfd is not None
        worker.pending_outcome = outcome
        try:
            signal.pidfd_send_signal(worker.pidfd, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if worker.child and worker.pid is not None and not worker.collected:
            # The unreaped leader pins its process group ID; kill its group too.
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if not _exited(worker.pidfd, self.kill_timeout):
            self._unresolved(worker, "termination_unconfirmed")
            return
        self._collect(worker, outcome)
        self._settle(worker)

    def _running(self, worker_id: str) -> _Worker:
        worker = self.workers.get(worker_id)
        if worker is None or worker.state != "running" or worker.pidfd is None:
            raise _failure("worker_not_running", "Worker is not an identified running process.")
        return worker

    def wait(self, worker_id: str, timeout: float) -> WorkerResult | None:
        """Return the settled result, or None while the exact worker still runs.

        Polling uses a private pidfd duplicate without holding the instance
        lock, so concurrent termination, status and result calls are not
        delayed by a long wait.
        """
        with self._lock:
            worker = self._running(worker_id)
            pidfd = os.dup(worker.pidfd)
        try:
            exited = _exited(pidfd, timeout)
        finally:
            os.close(pidfd)
        with self._lock:
            if self.workers.get(worker_id) is not worker or worker.state != "running" or worker.pidfd is None:
                # Settled concurrently (e.g. terminated); report what was recorded.
                return self.result(worker_id)
            if not exited:
                return None
            self._collect(worker, "exited")
            self._settle(worker)
            return self.result(worker_id)

    def complete(self, worker_id: str, timeout: float) -> WorkerResult:
        """Bounded completion: a timeout terminates; it never counts as success."""
        result = self.wait(worker_id, timeout)
        if result is not None:
            return result
        with self._lock:
            if self.workers[worker_id].state != "running":
                return self.result(worker_id)
            return self.terminate(worker_id, outcome="timed_out")

    @_serialized
    def terminate(self, worker_id: str, *, outcome: str = "terminated") -> WorkerResult:
        worker = self._running(worker_id)
        self._kill_and_reap(worker, outcome)
        return self.result(worker_id)

    @_serialized
    def resolve(self, worker_id: str) -> WorkerResult:
        """Re-examine an unresolved worker using fresh process and lease evidence."""
        worker = self.workers.get(worker_id)
        if worker is None:
            raise ValueError("worker_id")
        if self.failure is not None or worker.state in {"running", "released"}:
            return self.result(worker_id)
        if worker.state in {"intent", "exited"}:
            # Interrupted local spawn/settlement: re-derive from lease evidence.
            self._close_pidfd(worker)
            self._reconcile(worker)
        elif worker.pidfd is not None:
            if not _exited(worker.pidfd, 0):
                return self.result(worker_id)
            if not worker.collected:
                self._collect(worker, worker.pending_outcome or "exited")
            self._settle(worker)
        else:
            self._reconcile(worker)
        return self.result(worker_id)

    @_serialized
    def result(self, worker_id: str) -> WorkerResult:
        worker = self.workers[worker_id]
        return WorkerResult(worker_id, worker.state, worker.outcome, worker.exit_status, worker.reason)

    @_serialized
    def status(self) -> dict[str, Any]:
        states: dict[str, int] = {}
        for worker in self.workers.values():
            states[worker.state] = states.get(worker.state, 0) + 1
        return {
            "failure": self.failure,
            "accepting": self.failure is None and set(states) <= {"running", "released"},
            "states": states,
        }

    @_serialized
    def close(self) -> None:
        if self.failure is None:
            # Without its instance lock this object must never append again.
            self.failure = "worker_supervisor_closed"
        for worker in self.workers.values():
            self._close_pidfd(worker)
        if self._instance is not None:
            os.close(self._instance)
            self._instance = None

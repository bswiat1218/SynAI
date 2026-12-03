"""Single-flight, preemptible snapshot intelligence; no Broker authority."""

from __future__ import annotations

import fcntl
import hashlib
import importlib.metadata
import json
import logging
import math
import os
import resource
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import sysconfig
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from synai.coding_agent.context import ContextPackage
from synai.web.distributed import canonical_json
from synai.web.snapshots import SnapshotStore

from .worker_protocol import VERSION, WorkerError, WorkerProfile, authority, decode, encode, safe_path, validate_payload


_logger = logging.getLogger(__name__)
WorkerCustody = tuple[str, str, int]


def _identity(pid: int) -> dict[str, Any]:
    with open(f"/proc/{pid}/stat", "rb") as handle:
        fields = handle.read(4096).rsplit(b")", 1)[1].split()
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
        boot = handle.read(64).strip()
    return {
        "pid": pid, "start_ticks": int(fields[19]), "boot_id": boot,
        "pid_namespace": os.stat(f"/proc/{pid}/ns/pid").st_ino,
    }


class SnapshotWorker:
    """Trusted service interface. Inputs contain IDs, never a source host path.

    The installed interpreter and entry script are service configuration, not
    browser/model parameters. Linux pidfd and seccomp are mandatory.
    """

    def __init__(self, store: SnapshotStore, profile: WorkerProfile | None = None) -> None:
        self.store = store
        self.profile = profile or WorkerProfile()
        self.profile.validate()
        if sys.version_info[:2] != (3, 12) or sys.platform != "linux" or \
                not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            raise WorkerError("worker_unsupported")
        self._executable = os.path.abspath(sys.executable)
        self._executable_identity = self._file_identity(Path(self._executable))
        self._site_packages = sysconfig.get_path("purelib")
        installations = [
            item for item in importlib.metadata.distributions(path=[self._site_packages])
            if item.metadata["Name"].lower() == "synai"
        ]
        if len(installations) != 1:
            raise WorkerError("worker_not_installed")
        distribution = installations[0]
        self._entry = Path(distribution.locate_file(
            "synai/intelligence/worker_entry.py",
        ))
        if not self._entry.exists():
            installation = json.loads(distribution.read_text("direct_url.json") or "{}")
            url = urlsplit(installation.get("url", ""))
            if installation.get("dir_info") != {"editable": True} or url.scheme != "file" or url.netloc:
                raise WorkerError("worker_not_installed")
            self._entry = Path(unquote(url.path)) / "synai/intelligence/worker_entry.py"
        self._entry = self._entry.absolute()
        self._entry_identity = self._file_identity(self._entry)
        self._flight = threading.Lock()
        self._closed = threading.Event()
        self._unresolved: tuple[subprocess.Popen, int | None, int, dict[str, Any] | None, WorkerCustody | None] | None = None
        self._context_digest: str | None = None
        self.last_observation: dict[str, Any] = {}

    @staticmethod
    def _file_identity(path: Path) -> tuple[int, int, int, int]:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in {0, os.getuid()} or info.st_mode & 0o002:
            raise WorkerError("worker_installation_unsafe")
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def _check_authority(self, binding: dict[str, str]) -> None:
        status = self.store.snapshot_status(binding["project_id"], binding["snapshot_id"])
        if status["manifest_digest"] != binding["manifest_digest"] or \
                hashlib.sha256(canonical_json(status["manifest"])).hexdigest() != binding["manifest_digest"]:
            raise WorkerError("snapshot_digest_mismatch")
        self.store.registry.require_binding(
            binding["project_id"], str(status["source_device_id"]), str(status["workspace_binding_id"]),
        )
        manifest = status["manifest"]
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list) or \
                not 1 <= len(manifest["files"]) <= 500:
            raise WorkerError("snapshot_worker_limit")
        _, total = self.store._validate_client_manifest(manifest["files"])
        if type(status["total_bytes"]) is not int or status["total_bytes"] != total or total > 64 * 1024 * 1024:
            raise WorkerError("snapshot_worker_limit")

    def _lease(self) -> int:
        path = self.store.database.directory / "index-worker.lease"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or \
                    info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 8192:
                raise WorkerError("worker_state_unsafe")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WorkerError("worker_busy") from exc
            body = os.pread(fd, 8192, 0)
            if body:
                previous = decode(body)
                if set(previous) != {"version", "state", "identity"} or type(previous["version"]) is not int or \
                        previous["version"] != VERSION or \
                        previous["state"] not in {"intent", "running", "complete"}:
                    raise WorkerError("worker_recovery_unresolved")
                identity = previous["identity"]
                if previous["state"] == "running":
                    if not isinstance(identity, dict) or set(identity) != {
                        "pid", "start_ticks", "boot_id", "pid_namespace",
                    } or type(identity["pid"]) is not int or identity["pid"] <= 0:
                        raise WorkerError("worker_recovery_unresolved")
                    try:
                        current = _identity(identity["pid"])
                    except FileNotFoundError:
                        current = None
                    if current == identity:
                        raise WorkerError("worker_recovery_unresolved")
                # An inherited locked lease must be released before recovery.
                # Old work is never replayed; source staging uses its own journal.
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _record(self, fd: int, state: str, identity: dict[str, Any] | None) -> None:
        body = encode({"version": VERSION, "state": state, "identity": identity}, 8192)[4:]
        try:
            os.ftruncate(fd, 0)
            if os.pwrite(fd, body, 0) != len(body):
                raise WorkerError("worker_state_write")
            os.fsync(fd)
            directory = os.open(self.store.database.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as exc:
            _logger.warning("Snapshot worker state persistence failed: %s", type(exc).__name__)
            raise WorkerError("worker_state_write") from exc

    def _launch(self, channel: socket.socket, lease: int) -> subprocess.Popen:
        if self._file_identity(Path(self._executable)) != self._executable_identity or \
                self._file_identity(self._entry) != self._entry_identity:
            raise WorkerError("worker_installation_changed")
        return subprocess.Popen(
            [self._executable, "-I", "-S", "-B", str(self._entry), str(channel.fileno()),
             str(os.getpid()), json.dumps(self.profile.to_dict()), self._site_packages],
            pass_fds=(channel.fileno(), lease), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd="/", env={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
            start_new_session=True,
        )

    def _tick(self, deadline: float, cancellation: threading.Event | None) -> None:
        if self._closed.is_set() or cancellation is not None and cancellation.is_set():
            raise WorkerError("worker_cancelled")
        if time.monotonic() >= deadline:
            raise WorkerError("worker_timeout")

    def _receive(
        self, channel: socket.socket, deadline: float, cancellation: threading.Event | None,
    ) -> dict[str, Any]:
        def exact(length: int) -> bytes:
            data = bytearray()
            while len(data) < length:
                self._tick(deadline, cancellation)
                if not self._ready(channel, select.POLLIN, deadline):
                    continue
                try:
                    chunk = channel.recv(min(65536, length - len(data)))
                except BlockingIOError:
                    continue
                if not chunk:
                    raise WorkerError("ipc_truncated")
                data.extend(chunk)
            return bytes(data)

        size = struct.unpack("!I", exact(4))[0]
        if not 0 < size <= self.profile.response_bytes:
            raise WorkerError("ipc_size")
        return decode(exact(size))

    @staticmethod
    def _ready(channel: socket.socket, event: int, deadline: float) -> bool:
        poller = select.poll()
        poller.register(channel, event)
        return bool(poller.poll(max(0, min(20, int((deadline - time.monotonic()) * 1000)))))

    def _send(
        self, channel: socket.socket, frame: bytes, deadline: float, cancellation: threading.Event | None,
    ) -> None:
        remaining = memoryview(frame)
        while remaining:
            self._tick(deadline, cancellation)
            if self._ready(channel, select.POLLOUT, deadline):
                try:
                    written = channel.send(remaining[:65536])
                except BlockingIOError:
                    continue
                except BrokenPipeError as exc:
                    raise WorkerError("ipc_truncated") from exc
                if written == 0:
                    raise WorkerError("ipc_truncated")
                remaining = remaining[written:]

    def _verify_limits(self, pid: int) -> None:
        for limit, expected in (
            (resource.RLIMIT_AS, self.profile.address_space_bytes),
            (resource.RLIMIT_CPU, self.profile.cpu_seconds),
            (resource.RLIMIT_NOFILE, self.profile.file_descriptors),
            (resource.RLIMIT_CORE, 0),
        ):
            if resource.prlimit(pid, limit) != (expected, expected):
                raise WorkerError("worker_limits_unenforced")
        with open(f"/proc/{pid}/status", encoding="ascii") as handle:
            status = handle.read(16384)
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        if fields.get("NoNewPrivs", "").strip() != "1" or fields.get("Seccomp", "").strip() != "2":
            raise WorkerError("worker_limits_unenforced")
        if fields.get("Threads", "").strip() != "1":
            raise WorkerError("worker_limits_unenforced")
        with open(f"/proc/{pid}/task/{pid}/children", "rb") as handle:
            if handle.read(8192).strip():
                raise WorkerError("worker_descendants_unresolved")
        self.last_observation["limits"] = self.profile.to_dict()
        self.last_observation["seccomp"] = 2

    def run(
        self, project_id: str, snapshot_id: str, manifest_digest: str,
        kind: str, payload: dict[str, Any], *, cancellation: threading.Event | None = None,
        custody: WorkerCustody | None = None, custody_guard: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if (custody is None) != (custody_guard is None):
            raise WorkerError("worker_custody_invalid")
        binding = authority(project_id, snapshot_id, manifest_digest)
        validate_payload(kind, payload)
        frame = encode({
            "version": VERSION, "authority": binding, "kind": kind, "payload": payload,
            "data_root": str(self.store.database.storage.root),
            "snapshot_limits": asdict(self.store.limits),
        }, self.profile.request_bytes)
        if not self._flight.acquire(blocking=False):
            raise WorkerError("worker_busy")
        started = time.monotonic()
        deadline = started + self.profile.wall_seconds
        lease = pidfd = None
        process = None
        parent = child = None
        identity = None
        complete = False
        intent_recorded = False
        succeeded = False
        validated_output = None
        self.last_observation = {}
        try:
            self._tick(deadline, cancellation)
            retained = self._unresolved
            if retained is not None:
                # Retained custody blocks launch before any lease, intent or process. A call
                # bound to the retained task keeps the unresolved-cleanup classification; any
                # other or unidentified call never owned that process and is only held off.
                held = retained[4]
                if custody is not None and held is not None and held[0] == custody[0]:
                    raise WorkerError("worker_cleanup_unresolved")
                raise WorkerError("worker_custody_held")
            if kind == "expand" and (
                self._context_digest is None or
                hashlib.sha256(encode(payload["package"], self.profile.response_bytes)).hexdigest() != self._context_digest
            ):
                raise WorkerError("context_provenance_mismatch")
            self._check_authority(binding)
            lease = self._lease()
            if custody_guard is not None:
                custody_guard()
            self._record(lease, "intent", None)
            intent_recorded = True
            parent, child = socket.socketpair()
            parent.setblocking(False)
            if custody_guard is not None:
                custody_guard()
            self._tick(deadline, cancellation)
            process = self._launch(child, lease)
            child.close()
            child = None
            pidfd = os.pidfd_open(process.pid)
            identity = _identity(process.pid)
            self.last_observation["identity"] = identity
            self._record(lease, "running", identity)
            ready = self._receive(parent, min(deadline, started + self.profile.startup_seconds), cancellation)
            if ready != {"version": VERSION, "ready": True} or type(ready["version"]) is not int or \
                    ready["ready"] is not True:
                raise WorkerError("invalid_worker_startup")
            self._verify_limits(process.pid)
            self._tick(deadline, cancellation)
            self._send(parent, frame, deadline, cancellation)
            response = self._receive(parent, deadline, cancellation)
            # Consume EOF before success; duplicate frames and trailing bytes fail.
            while True:
                self._tick(deadline, cancellation)
                if self._ready(parent, select.POLLIN, deadline):
                    if parent.recv(1):
                        raise WorkerError("invalid_ipc")
                    break
            try:
                process.wait(timeout=min(self.profile.shutdown_seconds, max(0, deadline - time.monotonic())))
            except subprocess.TimeoutExpired as exc:
                raise WorkerError("worker_timeout") from exc
            if process.returncode != 0:
                raise WorkerError("worker_crashed")
            usage = response.pop("usage", None)
            if not isinstance(usage, dict) or set(usage) != {"cpu_seconds", "peak_rss_kib"} or \
                    type(usage["cpu_seconds"]) not in {int, float} or \
                    not math.isfinite(usage["cpu_seconds"]) or usage["cpu_seconds"] < 0 or \
                    type(usage["peak_rss_kib"]) is not int or usage["peak_rss_kib"] < 0:
                raise WorkerError("invalid_ipc")
            self.last_observation["usage"] = usage
            if response.get("ok") is False and set(response) == {"ok", "error"} and \
                    isinstance(response["error"], str) and 0 < len(response["error"]) <= 128:
                raise WorkerError(response["error"])
            if set(response) != {"ok", "output"} or response["ok"] is not True:
                raise WorkerError("invalid_ipc")
            output = response["output"]
            self._tick(deadline, cancellation)
            validated_output = self._validate_output(output, binding, kind, payload)
            self._check_authority(binding)
            self._tick(deadline, cancellation)
            succeeded = True
        except OSError as exc:
            _logger.warning("Snapshot worker system operation failed: %s", type(exc).__name__)
            raise WorkerError("worker_system_error") from exc
        finally:
            try:
                if process is not None:
                    if process.poll() is None:
                        if pidfd is None:
                            # Popen still owns an unreaped direct child, pinning PID.
                            process.kill()
                        else:
                            try:
                                signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        try:
                            process.wait(timeout=self.profile.shutdown_seconds)
                        except subprocess.TimeoutExpired as exc:
                            if lease is not None:
                                self._unresolved = (process, pidfd, lease, identity, custody)
                                pidfd = lease = None
                            raise WorkerError("worker_cleanup_unresolved") from exc
                    self.last_observation.update(
                        returncode=process.returncode, elapsed_seconds=time.monotonic() - started,
                        reaped=True, descendants_prevented="seccomp" if "seccomp" in self.last_observation else "trusted_bootstrap",
                    )
                complete = True
                if lease is not None and intent_recorded:
                    self._record(lease, "complete", identity)
                if succeeded:
                    tentative_digest = None
                    if kind in {"context", "expand"}:
                        tentative_digest = hashlib.sha256(
                            encode(validated_output, self.profile.response_bytes),
                        ).hexdigest()
                    self._tick(deadline, cancellation)
                    if tentative_digest is not None:
                        self._context_digest = tentative_digest
            except BaseException as exc:
                if process is not None and process.returncode is None and lease is not None:
                    self._unresolved = (process, pidfd, lease, identity, custody)
                    pidfd = lease = None
                    raise WorkerError("worker_cleanup_unresolved") from exc
                raise
            finally:
                close_error: OSError | None = None
                try:
                    for channel in (parent, child):
                        if channel is not None:
                            try:
                                channel.close()
                            except OSError as exc:
                                close_error = close_error or exc
                    for fd in (pidfd, lease):
                        if fd is not None:
                            try:
                                os.close(fd)
                            except OSError as exc:
                                close_error = close_error or exc
                finally:
                    self._flight.release()
                    self.last_observation["cleanup_complete"] = complete and close_error is None
                if close_error is not None:
                    raise WorkerError("worker_cleanup_unresolved") from close_error
        if validated_output is None:
            raise WorkerError("invalid_ipc")
        return validated_output

    def recover_task_custody(
        self, task_id: str, settle: Callable[[WorkerCustody, dict[str, Any]], None],
    ) -> None:
        """Settle only a retained exact child after pidfd exit and direct-child reaping."""
        if not self._flight.acquire(blocking=False):
            raise WorkerError("worker_busy")
        try:
            if self._closed.is_set() or self._unresolved is None:
                raise WorkerError("worker_custody_unavailable")
            process, pidfd, lease, identity, custody = self._unresolved
            if pidfd is None or identity is None or custody is None or custody[0] != task_id:
                raise WorkerError("worker_custody_unavailable")
            if process.poll() is None:
                try:
                    signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            try:
                process.wait(timeout=self.profile.shutdown_seconds)
            except subprocess.TimeoutExpired as exc:
                raise WorkerError("worker_cleanup_unresolved") from exc
            poller = select.poll()
            poller.register(pidfd, select.POLLIN)
            if not any(events & select.POLLIN for _, events in poller.poll(0)):
                raise WorkerError("worker_cleanup_unresolved")
            self._record(lease, "complete", identity)
            settle(custody, {
                "identity": dict(identity), "returncode": process.returncode,
                "pidfd_exit_observed": True, "reaped": True,
            })
            self._unresolved = None
            try:
                os.close(pidfd)
            finally:
                os.close(lease)
            self.last_observation.update(returncode=process.returncode, reaped=True, cleanup_complete=True)
        except OSError as exc:
            raise WorkerError("worker_cleanup_unresolved") from exc
        finally:
            self._flight.release()

    @staticmethod
    def _validate_output(
        output: object, binding: dict[str, str], kind: str, payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(output, dict) or set(output) != {"version", "authority", "kind", "result"} or \
                type(output["version"]) is not int or output["version"] != VERSION or \
                output["authority"] != binding or output["kind"] != kind:
            raise WorkerError("invalid_ipc")
        result = output["result"]
        if kind in {"context", "expand"}:
            try:
                package = ContextPackage.from_dict(result)
            except (ValueError, TypeError, KeyError, RecursionError) as exc:
                raise WorkerError("invalid_ipc") from exc
            expected_task = payload["task"] if kind == "context" else payload["package"]["result"]["task"]
            expected_budget = (payload.get("budget") or 12000) if kind == "context" else \
                payload["package"]["result"]["budget"]
            expected_reserve = int(expected_budget * 0.2) if kind == "context" else \
                payload["package"]["result"]["reserve"]
            if package.task != expected_task or package.budget != expected_budget or \
                    package.reserve != expected_reserve or len(package.items) > 256:
                raise WorkerError("invalid_ipc")
        elif kind == "verify":
            if not isinstance(result, dict) or set(result) != {"verified_files", "manifest_files"} or \
                    type(result["verified_files"]) is not int or type(result["manifest_files"]) is not int or \
                    not 1 <= result["verified_files"] == result["manifest_files"] <= 500:
                raise WorkerError("invalid_ipc")
        else:
            keys = {"ok", "operation", "workspace", "results", "result_count", "truncated",
                    "truncation_reasons", "limitations", "index"}
            if not isinstance(result, dict) or set(result) != keys or result["ok"] is not True or \
                    result["operation"] != payload["operation"] or result["workspace"] != "." or \
                    not isinstance(result["results"], list) or len(result["results"]) > 500 or \
                    type(result["result_count"]) is not int or result["result_count"] != len(result["results"]) or \
                    type(result["truncated"]) is not bool or \
                    any(not isinstance(item, dict) for item in result["results"]) or \
                    any(not isinstance(result[name], list) or any(not isinstance(v, str) for v in result[name])
                        for name in ("truncation_reasons", "limitations")):
                raise WorkerError("invalid_ipc")
            index = result["index"]
            if not isinstance(index, dict) or set(index) != {"indexed_files", "indexed_bytes", "scan_complete"} or \
                    type(index["indexed_files"]) is not int or not 0 <= index["indexed_files"] <= 500 or \
                    type(index["indexed_bytes"]) is not int or not 0 <= index["indexed_bytes"] <= 64 * 1024 * 1024 or \
                    type(index["scan_complete"]) is not bool:
                raise WorkerError("invalid_ipc")
            for record in result["results"]:
                if record.get("path") is not None and not safe_path(record["path"]):
                    raise WorkerError("invalid_ipc")
                for name in ("line", "end_line", "column"):
                    value = record.get(name)
                    if value is not None and (type(value) is not int or value < (0 if name == "column" else 1)):
                        raise WorkerError("invalid_ipc")
        return output

    def close(self) -> None:
        self._closed.set()
        deadline = time.monotonic() + self.profile.shutdown_seconds
        if not self._flight.acquire(timeout=self.profile.shutdown_seconds):
            raise WorkerError("worker_shutdown_unresolved")
        try:
            if self._unresolved is not None:
                process, pidfd, lease, identity, _ = self._unresolved
                if process.poll() is None:
                    if pidfd is not None:
                        try:
                            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    else:
                        process.kill()
                    try:
                        process.wait(timeout=max(0, deadline - time.monotonic()))
                    except subprocess.TimeoutExpired as exc:
                        raise WorkerError("worker_cleanup_unresolved") from exc
                try:
                    self._record(lease, "complete", identity)
                finally:
                    self._unresolved = None
                    try:
                        if pidfd is not None:
                            os.close(pidfd)
                    finally:
                        os.close(lease)
                self.last_observation.update(
                    returncode=process.returncode, reaped=True, cleanup_complete=True,
                )
        finally:
            self._flight.release()

    def __enter__(self) -> SnapshotWorker:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

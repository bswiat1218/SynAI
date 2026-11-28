"""Fixed Linux bootstrap. Limits precede imports of the source-processing stack."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import platform
import resource
import signal
import socket
import struct
import sys


def constrain(profile: dict, parent: int) -> None:
    if sys.version_info[:2] != (3, 12) or sys.platform != "linux":
        raise RuntimeError("unsupported worker platform")
    for limit, value in (
        (resource.RLIMIT_AS, profile["address_space_bytes"]),
        (resource.RLIMIT_CPU, profile["cpu_seconds"]),
        (resource.RLIMIT_NOFILE, profile["file_descriptors"]),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(limit, (value, value))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
        raise RuntimeError("parent identity unavailable")
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("no_new_privs unavailable")
    # RLIMIT_NPROC is UID-wide and ineffective for root. Deny creation/exec in
    # the kernel instead, including clone3, so no descendant can escape setsid.
    architectures = {
        "x86_64": (0xC000003E, (56, 57, 58, 59, 322, 435)),
        "aarch64": (0xC00000B7, (220, 221, 281, 435)),
    }
    architecture, denied = architectures[platform.machine()]

    class Filter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]

    class Program(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ushort), ("filters", ctypes.POINTER(Filter))]

    rules = [
        (0x20, 0, 0, 4), (0x15, 1, 0, architecture), (0x06, 0, 0, 0x80000000),
        (0x20, 0, 0, 0),
    ]
    # Reject x32 ABI syscall numbers as well as native process creation.
    if platform.machine() == "x86_64":
        rules.extend(((0x45, 0, 1, 0x40000000), (0x06, 0, 0, 0x80000000)))
    for number in denied:
        rules.extend(((0x15, 0, 1, number), (0x06, 0, 0, 0x00050000 | errno.EPERM)))
    rules.append((0x06, 0, 0, 0x7FFF0000))
    filters = (Filter * len(rules))(*(Filter(*rule) for rule in rules))
    program = Program(len(rules), filters)
    if libc.prctl(22, 2, ctypes.byref(program), 0, 0) != 0:
        raise RuntimeError("seccomp unavailable")


def receive(channel: socket.socket, maximum: int) -> dict:
    from synai.intelligence.worker_protocol import WorkerError, decode

    def exact(length: int) -> bytes:
        data = bytearray()
        while len(data) < length:
            chunk = channel.recv(min(65536, length - len(data)))
            if not chunk:
                raise WorkerError("ipc_truncated")
            data.extend(chunk)
        return bytes(data)

    size = struct.unpack("!I", exact(4))[0]
    if not 0 < size <= maximum:
        raise WorkerError("ipc_size")
    return decode(exact(size))


def execute(request: dict) -> dict:
    from synai.coding_agent.context import (
        ContextEngine, ContextExpansionRequest, ContextPackage, ContextRequest, _ContextDeadline,
    )
    from synai.intelligence.worker_protocol import VERSION, WorkerError, authority, validate_payload
    from synai.web.database import MetadataDatabase
    from synai.web.distributed import DistributedError, DistributedRegistry
    from synai.web.snapshots import SnapshotLimits, SnapshotStore

    if set(request) != {"version", "authority", "kind", "payload", "data_root", "snapshot_limits"} \
            or type(request["version"]) is not int or request["version"] != VERSION:
        raise WorkerError("invalid_request")
    binding = authority(**request["authority"])
    validate_payload(request["kind"], request["payload"])
    database = MetadataDatabase(request["data_root"])
    store = SnapshotStore(database, DistributedRegistry(database), SnapshotLimits(**request["snapshot_limits"]))

    def check() -> None:
        status = store.snapshot_status(binding["project_id"], binding["snapshot_id"])
        if status["manifest_digest"] != binding["manifest_digest"]:
            raise WorkerError("snapshot_digest_mismatch")
        store.registry.require_binding(
            binding["project_id"], str(status["source_device_id"]), str(status["workspace_binding_id"]),
        )

    check()
    with store.open_source(
        binding["project_id"], binding["snapshot_id"],
        expected_manifest_digest=binding["manifest_digest"], check_available=check,
    ) as source:
        source.verify_indexed_sources()
        payload = request["payload"]
        if request["kind"] == "verify":
            result = source.verify_indexed_sources()
        elif request["kind"] == "query":
            result = source.query(**payload)
        elif request["kind"] == "context":
            values = dict(payload)
            for name in ("previously_modified_files", "previous_context_selections"):
                values[name] = tuple(values.get(name, ()))
            context = ContextRequest(repository=source.index, **values)
            context.validate(ContextEngine().limits)
            try:
                # The parent supplies the hard deadline. Do not create a timer
                # thread or turn a deadline into a minimal successful package.
                result = ContextEngine()._build(context, None).to_dict()
            except _ContextDeadline as exc:
                raise WorkerError("context_timeout") from exc
        else:
            envelope = payload["package"]
            if set(envelope) != {"version", "authority", "kind", "result"} or \
                    envelope["version"] != VERSION or envelope["authority"] != binding or \
                    envelope["kind"] not in {"context", "expand"}:
                raise WorkerError("context_provenance_mismatch")
            package = ContextPackage.from_dict(envelope["result"])
            result = ContextEngine().expand_context(
                package, ContextExpansionRequest(**payload["request"]), source.index,
            ).to_dict()
        source.verify_indexed_sources()
        check()
        return {"version": VERSION, "authority": binding, "kind": request["kind"], "result": result}


def main() -> None:
    # Arguments are generated exclusively by the supervisor, never from IPC.
    profile = json.loads(sys.argv[3])
    channel = socket.socket(fileno=int(sys.argv[1]))
    constrain(profile, int(sys.argv[2]))
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), sys.argv[4]]
    from synai.intelligence.worker_protocol import VERSION, WorkerError, WorkerProfile, encode
    from synai.web.distributed import DistributedError

    WorkerProfile(**profile).validate()
    channel.sendall(encode({"version": VERSION, "ready": True}, profile["response_bytes"]))
    try:
        request = receive(channel, profile["request_bytes"])
        request["data_root"] = Path(request["data_root"])
        response = {"ok": True, "output": execute(request)}
    except WorkerError as exc:
        response = {"ok": False, "error": exc.code}
    except DistributedError as exc:
        response = {"ok": False, "error": exc.code}
    except MemoryError:
        response = {"ok": False, "error": "memory_exhausted"}
    except (ValueError, TypeError, KeyError):
        response = {"ok": False, "error": "invalid_request"}
    usage = resource.getrusage(resource.RUSAGE_SELF)
    response["usage"] = {"cpu_seconds": usage.ru_utime + usage.ru_stime, "peak_rss_kib": usage.ru_maxrss}
    try:
        channel.sendall(encode(response, profile["response_bytes"]))
    except WorkerError:
        channel.sendall(encode(
            {"ok": False, "error": "ipc_size", "usage": response["usage"]}, profile["response_bytes"],
        ))
    finally:
        channel.close()


if __name__ == "__main__":
    main()

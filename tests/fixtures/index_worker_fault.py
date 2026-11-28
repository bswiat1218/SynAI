"""Fixed offline fault program. It is never selectable by production IPC."""

import json
import os
import resource
import signal
import socket
import struct
import sys
import time
from pathlib import Path

# Mirror worker_entry.main(): -S skips editable-install .pth files.
sys.path[:0] = [str(Path(__file__).resolve().parents[2]), sys.argv[4]]
from synai.intelligence import worker_entry


worker_entry.constrain(json.loads(sys.argv[3]), int(sys.argv[2]))
mode = sys.argv[5]
if mode == "startup":
    time.sleep(60)
from synai.intelligence.index import RepositoryIndex
from synai.intelligence.worker_protocol import encode
from synai.web.snapshots import SnapshotStore, _SnapshotRepositoryIndex


original_execute = worker_entry.execute


def execute(request):
    root = Path(request["data_root"])

    def blocked(*args, **kwargs):
        (root / "phase").write_text(mode)
        if mode == "blocked_read":
            descriptor = os.open(root / "blocked-source", os.O_RDONLY)
            try:
                os.read(descriptor, 1)
            finally:
                os.close(descriptor)
        elif mode == "cpu":
            while True:
                pass
        elif mode == "memory":
            bytearray(2 * 1024 * 1024 * 1024)
        else:
            time.sleep(60)

    if mode in {"capture", "cpu", "memory"}:
        _SnapshotRepositoryIndex._capture = blocked
    elif mode == "parser":
        RepositoryIndex._parse_file = blocked
    elif mode == "blocked_read":
        SnapshotStore._read_private_file = blocked
    elif mode == "changed_object":
        SnapshotStore._read_private_file = lambda *args, **kwargs: b"changed"
    elif mode == "missing_object":
        def missing(*args, **kwargs):
            raise FileNotFoundError("injected missing snapshot object")
        SnapshotStore._read_private_file = missing
    elif mode == "replaced_view":
        original_check = _SnapshotRepositoryIndex._check_view_locked

        def replaced(index):
            index._view_identity = (0, 0)
            original_check(index)

        _SnapshotRepositoryIndex._check_view_locked = replaced
    elif mode == "revoke":
        from synai.web.database import MetadataDatabase
        database = MetadataDatabase(root)
        with database.connect() as connection:
            connection.execute("UPDATE workspace_bindings SET state = 'revoked'")
    elif mode == "crash":
        os._exit(73)
    elif mode == "signal":
        os.kill(os.getpid(), signal.SIGTERM)
    elif mode == "fork":
        for action in (
            os.fork,
            lambda: os.posix_spawn(sys.executable, [sys.executable, "-c", "import os; os.setsid()"], {}),
            lambda: os.execv(sys.executable, [sys.executable, "-c", "pass"]),
        ):
            try:
                action()
            except PermissionError:
                continue
            raise AssertionError("process creation unexpectedly permitted")
        (root / "phase").write_text("denied")
    elif mode == "native_creation":
        import ctypes
        import errno
        import platform
        import threading
        libc = ctypes.CDLL(None, use_errno=True)
        numbers = (56, 57, 58, 59, 322, 435) if platform.machine() == "x86_64" else (220, 221, 281, 435)
        for number in numbers:
            assert libc.syscall(number, 0, 0, 0, 0, 0, 0) == -1
            assert ctypes.get_errno() == errno.EPERM
        try:
            threading.Thread(target=lambda: None).start()
        except RuntimeError:
            pass
        else:
            raise AssertionError("thread creation unexpectedly permitted")
    elif mode == "x32":
        import ctypes
        ctypes.CDLL(None).syscall(0x40000000)
        raise AssertionError("alternate ABI unexpectedly permitted")
    elif mode == "overbudget":
        request["payload"]["budget"] = 48000
    result = original_execute(request)
    if request["kind"] == "expand":
        if mode == "expansion_budget":
            result["result"]["budget"] += 100
            result["result"]["remaining_budget"] += 100
        elif mode == "expansion_reserve":
            result["result"]["reserve"] += 1
            result["result"]["remaining_budget"] -= 1
    return result


worker_entry.execute = execute
if mode in {"oversize", "truncated", "malformed", "unexpected", "exit", "trailing", "wrong_provenance", "wrongpath"}:
    channel = socket.socket(fileno=int(sys.argv[1]))
    profile = json.loads(sys.argv[3])
    channel.sendall(encode({"version": 1, "ready": True}, profile["response_bytes"]))
    request = worker_entry.receive(channel, profile["request_bytes"])
    if mode == "oversize":
        channel.sendall(struct.pack("!I", profile["response_bytes"] + 1))
    elif mode == "truncated":
        channel.sendall(struct.pack("!I", 100) + b"{}")
    elif mode == "malformed":
        channel.sendall(struct.pack("!I", 1) + b"{")
    elif mode == "unexpected":
        channel.sendall(encode({"ok": True, "output": {}}, profile["response_bytes"]))
    elif mode in {"trailing", "wrong_provenance", "wrongpath"}:
        request["data_root"] = Path(request["data_root"])
        result = original_execute(request)
        if mode == "wrong_provenance":
            result["authority"]["snapshot_id"] = "0" * 32
        if mode == "wrongpath":
            result["result"]["results"][0]["path"] = "/etc/passwd"
        usage = resource.getrusage(resource.RUSAGE_SELF)
        channel.sendall(encode({
            "ok": True, "output": result,
            "usage": {"cpu_seconds": usage.ru_utime + usage.ru_stime, "peak_rss_kib": usage.ru_maxrss},
        }, profile["response_bytes"]))
        if mode == "trailing":
            channel.sendall(b"x")
    channel.close()
else:
    worker_entry.main()

"""Bounded JSON framing shared by the supervisor and its fixed worker."""

from __future__ import annotations

import json
import math
import struct
from dataclasses import asdict, dataclass
from typing import Any


VERSION = 1
OPERATIONS = {
    "get_project_structure": None, "find_symbol": "name", "find_definition": "name",
    "find_references": "name", "find_callers": "name", "find_implementations": "name",
    "find_imports": "query", "find_tests": None, "search_code": "query",
    "get_diagnostics": None,
}


class WorkerError(Exception):
    """An explicit failed operation; never a substitute context package."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class WorkerProfile:
    version: int = 1
    address_space_bytes: int = 1024 * 1024 * 1024
    cpu_seconds: int = 20
    file_descriptors: int = 64
    request_bytes: int = 256 * 1024
    response_bytes: int = 1024 * 1024
    wall_seconds: float = 30.0
    startup_seconds: float = 5.0
    shutdown_seconds: float = 2.0

    def validate(self) -> None:
        if type(self.version) is not int or self.version != VERSION:
            raise WorkerError("unsupported_profile")
        for name, floor, ceiling in (
            ("address_space_bytes", 64 * 1024 * 1024, 1024 * 1024 * 1024),
            ("cpu_seconds", 1, 20), ("file_descriptors", 16, 64),
            ("request_bytes", 1024, 256 * 1024),
            ("response_bytes", 1024, 1024 * 1024),
        ):
            value = getattr(self, name)
            if type(value) is not int or not floor <= value <= ceiling:
                raise WorkerError("invalid_profile")
        for name, ceiling in (
            ("wall_seconds", 30), ("startup_seconds", 5), ("shutdown_seconds", 2),
        ):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= ceiling:
                raise WorkerError("invalid_profile")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def encode(value: object, maximum: int) -> bytes:
    pending = [(value, 0)]
    cost = 0
    while pending:
        item, depth = pending.pop()
        cost += 1
        if depth > 32 or cost > maximum:
            raise WorkerError("ipc_size")
        if isinstance(item, str):
            cost += len(item)
        elif isinstance(item, dict):
            if len(item) > maximum or any(not isinstance(key, str) for key in item):
                raise WorkerError("invalid_ipc")
            pending.extend((part, depth + 1) for pair in item.items() for part in pair)
        elif isinstance(item, (list, tuple)):
            if len(item) > maximum:
                raise WorkerError("ipc_size")
            pending.extend((part, depth + 1) for part in item)
        elif type(item) is int and item.bit_length() > 64 or \
                type(item) is float and not math.isfinite(item):
            raise WorkerError("invalid_ipc")
        elif item is not None and type(item) not in (int, float, bool):
            raise WorkerError("invalid_ipc")
        if len(pending) + cost > maximum:
            raise WorkerError("ipc_size")
    body = json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if not 0 < len(body) <= maximum:
        raise WorkerError("ipc_size")
    return struct.pack("!I", len(body)) + body


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise WorkerError("invalid_ipc")
        result[key] = value
    return result


def decode(body: bytes) -> dict[str, Any]:
    try:
        value = json.loads(body, object_pairs_hook=_pairs, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise WorkerError("invalid_ipc") from exc
    if not isinstance(value, dict):
        raise WorkerError("invalid_ipc")
    return value


def _reject_constant(value: str) -> None:
    raise WorkerError("invalid_ipc")


def authority(project_id: object, snapshot_id: object, manifest_digest: object) -> dict[str, str]:
    for value, length in ((project_id, 32), (snapshot_id, 32), (manifest_digest, 64)):
        if not isinstance(value, str) or len(value) != length or any(c not in "0123456789abcdef" for c in value):
            raise WorkerError("invalid_authority")
    return {"project_id": project_id, "snapshot_id": snapshot_id, "manifest_digest": manifest_digest}


def validate_payload(kind: object, payload: object) -> None:
    if not isinstance(payload, dict):
        raise WorkerError("invalid_request")
    if kind == "verify":
        if payload:
            raise WorkerError("invalid_request")
    elif kind == "query":
        if set(payload) != {"operation", "arguments"}:
            raise WorkerError("invalid_request")
        operation, arguments = payload["operation"], payload["arguments"]
        if not isinstance(operation, str) or operation not in OPERATIONS or not isinstance(arguments, dict):
            raise WorkerError("invalid_request")
        key = OPERATIONS[operation]
        if set(arguments) != ({key} if key else set()):
            raise WorkerError("invalid_request")
        if any(not isinstance(v, str) or not v.strip() or len(v) > 512 for v in arguments.values()):
            raise WorkerError("invalid_request")
    elif kind == "context":
        allowed = {
            "task", "task_metadata", "current_plan_step", "previously_modified_files",
            "previous_context_selections", "budget", "result_limit",
        }
        if "task" not in payload or not set(payload) <= allowed:
            raise WorkerError("invalid_request")
        for name, maximum in (("task", 16384), ("task_metadata", 4096), ("current_plan_step", 4096)):
            value = payload.get(name)
            if (name == "task" and (not isinstance(value, str) or not value.strip())) or (
                value is not None and (not isinstance(value, str) or len(value) > maximum)
            ):
                raise WorkerError("invalid_request")
        for name in ("previously_modified_files", "previous_context_selections"):
            paths = payload.get(name, [])
            if not isinstance(paths, list) or len(paths) > 128 or any(not safe_path(p) for p in paths):
                raise WorkerError("invalid_request")
        for name, maximum in (("budget", 48000), ("result_limit", 12)):
            value = payload.get(name)
            if value is not None and (type(value) is not int or not 1 <= value <= maximum):
                raise WorkerError("invalid_request")
    elif kind == "expand":
        if set(payload) != {"package", "request"} or not isinstance(payload["package"], dict):
            raise WorkerError("invalid_request")
        request = payload["request"]
        if not isinstance(request, dict) or not {"target", "query"} <= set(request) or not set(request) <= {
            "target", "query", "path", "start_line", "end_line",
        }:
            raise WorkerError("invalid_request")
        if not isinstance(request["target"], str) or request["target"] not in {
            "file", "symbol", "callers", "references", "tests", "imports",
        }:
            raise WorkerError("invalid_request")
        if not isinstance(request["query"], str) or not request["query"].strip() or len(request["query"]) > 512:
            raise WorkerError("invalid_request")
        if request.get("path") is not None and not safe_path(request["path"]):
            raise WorkerError("invalid_request")
        if request["target"] == "file" and not safe_path(request.get("path") or request["query"]):
            raise WorkerError("invalid_request")
        start, end = request.get("start_line"), request.get("end_line")
        if (start is None) != (end is None) or (start is not None and (
            type(start) is not int or type(end) is not int or not 1 <= start <= end <= 1_048_576
        )):
            raise WorkerError("invalid_request")
    else:
        raise WorkerError("invalid_request")


def safe_path(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 512 and "\\" not in value and "\x00" not in value \
        and len(value.split("/")) <= 16 and all(p not in {"", ".", ".."} for p in value.split("/"))

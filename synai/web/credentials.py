"""Core credential file standard shared by the Core Broker control app and transport."""

from __future__ import annotations

import os
import stat
from pathlib import Path

MAX_CREDENTIAL_BYTES = 1024 * 1024


def _trusted_owner(uid: int) -> bool:
    return uid in {0, os.geteuid()}


def _ancestors_safe(directory: str) -> bool:
    """Refuse ancestors that group or others may modify, except sticky directories."""
    current = directory
    while True:
        info = os.stat(current)
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            return False
        parent = os.path.dirname(current)
        if parent == current:
            return True
        current = parent


def read_credential_file(path: Path, *, private: bool) -> bytes:
    """Read one credential through a no-follow descriptor after applying the Core standard.

    The file is opened relative to a descriptor of its parent directory, which must be owned
    by the effective user or root and must not be writable by group or others; no ancestor
    may be group/world-writable unless sticky. The file must be a non-empty regular file
    reached without a final symlink, owned by the effective user or root and not writable by
    group or others; a private key must have no group or other permission bits. The returned
    bytes are the exact content that was checked.
    """
    path = Path(path)
    if not path.name or path.name in {".", ".."}:
        raise ValueError("Core Broker transport credential is unavailable")
    directory = None
    descriptor = None
    try:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        parent = os.fstat(directory)
        resolved = os.path.realpath(f"/proc/self/fd/{directory}") if os.path.isdir("/proc/self/fd") else str(
            path.parent.resolve(strict=True)
        )
        if not _trusted_owner(parent.st_uid) or parent.st_mode & 0o022 or not _ancestors_safe(resolved):
            raise ValueError("Core Broker transport credential permissions are unsafe")
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory,
        )
    except OSError as exc:
        if descriptor is not None:
            os.close(descriptor)
        raise ValueError("Core Broker transport credential is unavailable") from exc
    finally:
        if directory is not None:
            os.close(directory)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_CREDENTIAL_BYTES
            or not _trusted_owner(info.st_uid) or info.st_mode & 0o022
            or private and (info.st_uid != os.geteuid() or info.st_mode & 0o077)
        ):
            raise ValueError("Core Broker transport credential permissions are unsafe")
        chunks = []
        remaining = MAX_CREDENTIAL_BYTES + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)
    content = b"".join(chunks)
    if not 0 < len(content) <= MAX_CREDENTIAL_BYTES:
        raise ValueError("Core Broker transport credential size is invalid")
    return content


def check_credential_file(path: Path, *, private: bool) -> None:
    read_credential_file(path, private=private)

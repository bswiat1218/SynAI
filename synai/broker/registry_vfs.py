"""Explicit offline binding of a registry to the pinned dirfd SQLite VFS.

Class A integration only. Nothing here is reached from production defaults:
a caller must construct :class:`PinnedDirfdVfs` with an exact extension digest
and SQLite version and bind it to a registry before ``initialize``. Any doubt
leaves the registry permanently unable to open a connection; it never falls
back to SQLite's default VFS. Loading a native extension into the process does
not establish registry-owner identity separation, memory safety or custody.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import os
import re
import sqlite3
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from synai.broker.protocol import BrokerError

if TYPE_CHECKING:
    from synai.broker.filesystem import Directory
    from synai.broker.registry import BrokerRegistry

MAX_EXTENSION_BYTES = 16 * 1024 * 1024
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_IDENTIFIER = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]{0,63}\Z")

# The dirfd VFS root is process-wide and immutable once configured, so the
# loaded extension and its root are tracked for the whole process.
_PROCESS_LOCK = threading.Lock()
_PROCESS_STATE: dict[str, object] = {}


def _unavailable(message: str) -> BrokerError:
    return BrokerError("registry_vfs_unavailable", message, 503)


@dataclass(frozen=True)
class PinnedVfsConfig:
    extension_path: Path
    extension_sha256: str
    sqlite_version: str
    vfs_name: str = "dirfd_prototype"
    entrypoint: str = "sqlite3_dirfdvfs_init"

    def __post_init__(self) -> None:
        if not isinstance(self.extension_path, Path) or not self.extension_path.is_absolute():
            raise ValueError("Pinned VFS extension path must be absolute")
        if not isinstance(self.extension_sha256, str) or not _SHA256.match(self.extension_sha256):
            raise ValueError("Pinned VFS digest must be a lowercase SHA-256 hex string")
        if not isinstance(self.sqlite_version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", self.sqlite_version):
            raise ValueError("Pinned SQLite version must be an exact x.y.z version")
        for value in (self.vfs_name, self.entrypoint):
            if not isinstance(value, str) or not _IDENTIFIER.match(value):
                raise ValueError("Pinned VFS name and entry point must be plain identifiers")


class PinnedDirfdVfs:
    """Loads one pinned VFS build and opens registry connections only through it."""

    def __init__(self, config: PinnedVfsConfig) -> None:
        if not isinstance(config, PinnedVfsConfig):
            raise TypeError("PinnedDirfdVfs requires a PinnedVfsConfig")
        self.config = config
        self._root: tuple[int, int] | None = None

    def bind(self, registry: BrokerRegistry) -> None:
        """Bind before ``initialize``; any failure poisons the registry's connections."""
        from synai.broker.registry import RegistryTrust

        if registry.trust is not RegistryTrust.STORAGE_UNVERIFIED or registry.failure_code is not None:
            raise _unavailable("Pinned VFS must be bound before the registry is initialized.")
        if registry.connection_factory is not None:
            raise _unavailable("Registry already has a connection binding.")
        try:
            directory = registry._state_directory()
            root = self._load(directory)
        except BaseException as exc:
            registry.connection_factory = _refuse_connection
            if isinstance(exc, BrokerError):
                raise
            if isinstance(exc, (OSError, sqlite3.Error, ValueError)):
                raise _unavailable("Pinned SQLite VFS could not be loaded.") from exc
            raise
        self._root = root
        registry.connection_factory = self.connect

    def is_bound(self, registry: BrokerRegistry) -> bool:
        return self._root is not None and registry.connection_factory == self.connect

    def _load(self, directory: Directory) -> tuple[int, int]:
        info = os.fstat(directory.fd)
        root = (info.st_dev, info.st_ino)
        if sqlite3.sqlite_version != self.config.sqlite_version:
            raise _unavailable("Process SQLite engine does not match the pinned version.")
        if not hasattr(sqlite3.Connection, "load_extension"):
            raise _unavailable("Process SQLite engine cannot load the pinned VFS.")
        with _PROCESS_LOCK:
            if _PROCESS_STATE:
                if _PROCESS_STATE.get("poisoned"):
                    raise _unavailable("An earlier pinned VFS load failed; restart is required.")
                if _PROCESS_STATE.get("config") != self.config or _PROCESS_STATE.get("root") != root:
                    raise _unavailable("Process VFS root or build is already bound differently.")
                return root
            self._load_extension(directory.fd)
            _PROCESS_STATE.clear()
            _PROCESS_STATE.update(config=self.config, root=root)
            return root

    def _read_extension(self) -> bytes:
        descriptor = os.open(self.config.extension_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022
                or info.st_uid not in {0, os.geteuid()}
                or info.st_size > MAX_EXTENSION_BYTES
            ):
                raise _unavailable("Pinned VFS extension file is unsafe.")
            chunks: list[bytes] = []
            remaining = MAX_EXTENSION_BYTES + 1
            while chunk := os.read(descriptor, min(65536, remaining)):
                chunks.append(chunk)
                remaining -= len(chunk)
                if remaining <= 0:
                    raise _unavailable("Pinned VFS extension file is too large.")
            return b"".join(chunks)
        finally:
            os.close(descriptor)

    def _sealed_copy(self, image: bytes) -> int:
        # A same-UID writer can rewrite the source file after hashing, and a
        # private file mapping observes such writes. Load a sealed private copy
        # whose bytes are re-verified after sealing instead.
        if not hasattr(os, "memfd_create") or not hasattr(os, "MFD_ALLOW_SEALING"):
            raise _unavailable("Sealed extension loading is unavailable.")
        descriptor = os.memfd_create("synai-pinned-vfs", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        try:
            view = memoryview(image)
            while view:
                view = view[os.write(descriptor, view):]
            fcntl.fcntl(
                descriptor, fcntl.F_ADD_SEALS,
                fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL,
            )
            required = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
            if fcntl.fcntl(descriptor, fcntl.F_GET_SEALS) & required != required:
                raise _unavailable("Pinned VFS extension copy could not be sealed.")
            if os.fstat(descriptor).st_size != len(image):
                raise _unavailable("Pinned VFS extension copy is incomplete.")
            digest = hashlib.sha256(os.pread(descriptor, len(image) + 1, 0)).hexdigest()
            if not hmac.compare_digest(digest, self.config.extension_sha256):
                raise _unavailable("Sealed VFS extension digest does not match.")
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def _load_extension(self, root_fd: int) -> None:
        image = self._read_extension()
        if not hmac.compare_digest(hashlib.sha256(image).hexdigest(), self.config.extension_sha256):
            raise _unavailable("Pinned VFS extension digest does not match.")
        descriptor = self._sealed_copy(image)
        try:
            sealed = os.fstat(descriptor)
            # From here native code may have been mapped or registered; any
            # failure poisons the process until restart.
            _PROCESS_STATE["poisoned"] = True
            loader = sqlite3.connect(":memory:")
            try:
                loader.enable_load_extension(True)
                try:
                    loader.load_extension(f"/proc/self/fd/{descriptor}", entrypoint=self.config.entrypoint)
                finally:
                    loader.enable_load_extension(False)
                # dlopen can return an earlier object loaded under the same
                # /proc/self/fd name; require an executable mapping of this inode.
                if not _maps_executable_inode(sealed.st_dev, sealed.st_ino):
                    raise _unavailable("Loaded VFS is not the sealed pinned image.")
                row = loader.execute("SELECT dirfd_vfs_root(?)", (root_fd,)).fetchone()
            finally:
                loader.close()
            if row != (self.config.vfs_name,):
                raise _unavailable("Pinned VFS did not accept the registry root.")
        finally:
            os.close(descriptor)

    def connect(self, directory: Directory, name: str) -> sqlite3.Connection:
        if self._root is None:
            raise _unavailable("Pinned VFS is not bound.")
        info = os.fstat(directory.fd)
        if (info.st_dev, info.st_ino) != self._root:
            raise _unavailable("Registry directory is not the pinned VFS root.")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}", name):
            raise _unavailable("Registry name is not representable by the pinned VFS.")
        connection = sqlite3.connect(
            f"file:{name}?vfs={self.config.vfs_name}&mode=rw",
            uri=True, timeout=2, isolation_level=None,
        )
        try:
            # The dirfd VFS reports root-relative names; SQLite's default VFS
            # would report an absolute path for the same main database.
            main = [row for row in connection.execute("PRAGMA database_list") if row[1] == "main"]
            if main != [(0, "main", name)]:
                raise _unavailable("Registry connection is not using the pinned VFS.")
        except BaseException:
            connection.close()
            raise
        return connection


def _maps_executable_inode(device: int, inode: int) -> bool:
    expected = f"{os.major(device):02x}:{os.minor(device):02x}"
    with open("/proc/self/maps", encoding="ascii", errors="replace") as maps:
        for line in maps:
            fields = line.split(maxsplit=5)
            if len(fields) >= 5 and "x" in fields[1] and fields[3] == expected and fields[4] == str(inode):
                return True
    return False


def _refuse_connection(directory: Directory, name: str) -> sqlite3.Connection:
    raise _unavailable("Pinned SQLite VFS binding failed; restart and operator recovery are required.")

"""Registry owner over the pinned dirfd SQLite VFS: Class A integration tests.

The VFS root is process-wide and immutable, so the positive path runs in a
child process. Both IPC ends still run as one OS user with injected peer
credentials: this exercises the owner IPC and registry-open path through the
native VFS, not identity separation, socket/file custody, or memory safety of
the native code.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from synai.broker import registry_vfs
from synai.broker.protocol import BrokerError, sign_claim
from synai.broker.registry import BrokerRegistry, RegistryTrust
from synai.broker.registry_owner import RegistryOwnerServer
from synai.broker.registry_vfs import PinnedDirfdVfs, PinnedVfsConfig
from tests.test_broker import CLAIM_PRIVATE, claim, config
from tests.test_broker_registry_owner import (
    BROKER_UID, EGID, EUID, KEY, TASK, OwnerHarness, broker_credentials,
)

REPOSITORY = Path(__file__).resolve().parents[1]
BUILT_EXTENSION = REPOSITORY / "prototypes" / "sqlite-dirfd-vfs" / "dirfd_vfs.so"
REQUIRED = os.environ.get("SYNAI_REQUIRE_DIRFD_VFS") == "1"
CHILD = os.environ.get("SYNAI_DIRFD_VFS_CHILD") == "1"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def private_copy(source: Path, directory: Path) -> Path:
    target = directory / "pinned-dirfd-vfs.so"
    shutil.copyfile(source, target)
    os.chmod(target, 0o500)
    return target


def unbound_registry(root: Path) -> BrokerRegistry:
    selected = replace(config(root), service_uid=BROKER_UID)
    return BrokerRegistry(selected, storage_owner=(EUID, EGID))


class PinnedVfsChildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        base = Path(cls.temporary.name)
        extension = private_copy(BUILT_EXTENSION, base)
        cls.pin = PinnedVfsConfig(
            extension_path=extension, extension_sha256=sha256(extension),
            sqlite_version=sqlite3.sqlite_version,
        )
        cls.vfs = PinnedDirfdVfs(cls.pin)
        cls.registry = unbound_registry(base / "broker")
        cls.vfs.bind(cls.registry)
        cls.registry.initialize(storage_verified=True, provision=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.registry.close()
        cls.temporary.cleanup()

    def test_owner_ipc_and_registry_open_use_the_pinned_vfs(self) -> None:
        server = RegistryOwnerServer(
            self.registry, KEY, broker_uid=BROKER_UID, peer_credentials=broker_credentials,
            frame_timeout=2.0, pinned_vfs=self.vfs,
        )
        self.assertTrue(self.vfs.is_bound(self.registry))
        observed: list[tuple[list[tuple[object, ...]], str]] = []
        bound = self.registry.connection_factory

        def recording(directory, name):
            connection = bound(directory, name)
            listing = [tuple(row) for row in connection.execute("PRAGMA database_list")]
            try:
                connection.execute(
                    "ATTACH DATABASE ? AS probe",
                    (f"file:/proc/self/fd/{directory.fd}/{name}?mode=ro",),
                )
            except sqlite3.OperationalError:
                attach = "refused"
            else:
                connection.execute("DETACH DATABASE probe")
                attach = "accepted"
            observed.append((listing, attach))
            return connection

        self.registry.connection_factory = recording
        harness = OwnerHarness(server)
        try:
            client = harness.client()
            prepare = claim("prepare", {}, task_id=TASK)
            digest = client.authorize(prepare, sign_claim(prepare, CLAIM_PRIVATE))
            self.assertRegex(digest, r"\A[a-f0-9]{64}\Z")
            with self.assertRaises(BrokerError) as custody:
                client.complete_operation(prepare.operation_id, "completed")
            self.assertEqual(custody.exception.code, "registry_owner_custody_unverified")
            client.complete_operation(prepare.operation_id, "uncertain")
            self.assertEqual(client.task(TASK)["state"], "preparing")
            self.assertEqual(client.task_slot(TASK)["task_id"], TASK)
            self.assertIsNone(client.latched)
        finally:
            harness.join()
            self.registry.connection_factory = bound
        self.assertIsNone(server.failed)
        self.assertGreaterEqual(len(observed), 4)
        for listing, attach in observed:
            # Root-relative name and refused slash path are dirfd-VFS behaviour.
            self.assertEqual(listing, [(0, "main", "broker.sqlite3")])
            self.assertEqual(attach, "refused")
        # The native code executes from the sealed private copy, so a same-UID
        # rewrite of the configured file after hashing cannot change it.
        source = os.stat(self.pin.extension_path)
        executable = [line.split() for line in Path("/proc/self/maps").read_text().splitlines()
                      if len(line.split()) >= 6 and "x" in line.split()[1]]
        self.assertTrue(any(fields[5].startswith("/memfd:synai-pinned-vfs") for fields in executable))
        self.assertFalse(any(fields[4] == str(source.st_ino) for fields in executable))
        os.chmod(self.pin.extension_path, 0o700)
        self.pin.extension_path.write_bytes(b"replaced after hashing")
        with self.registry.connect() as connection:
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
        state = self.registry.config.state_dir
        for leftover in ("broker.sqlite3-wal", "broker.sqlite3-shm", "registry-interrupted"):
            self.assertFalse((state / leftover).exists(), leftover)

        # Restart in the same process: a fresh registry must bind the same build
        # and root again and verify the sealed ledger written through the VFS.
        restarted = BrokerRegistry(self.registry.config, storage_owner=(EUID, EGID))
        self.addCleanup(restarted.close)
        PinnedDirfdVfs(self.pin).bind(restarted)
        restarted.initialize(storage_verified=True)
        self.assertIs(restarted.trust, RegistryTrust.RECOVERABLE)
        with restarted.connect() as connection:
            row = connection.execute("SELECT state FROM broker_tasks WHERE task_id = ?", (TASK,)).fetchone()
        self.assertEqual(row["state"], "uncertain")

    def test_default_vfs_control_differs_on_the_discriminators(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "control.sqlite3"
            sqlite3.connect(path).close()
            control = sqlite3.connect(f"file:{path}?mode=rw", uri=True)
            try:
                listing = [tuple(row) for row in control.execute("PRAGMA database_list")]
                self.assertEqual(listing, [(0, "main", str(path))])
                control.execute("ATTACH DATABASE ? AS probe", (f"file:{path}?mode=ro",))
            finally:
                control.close()

    def test_other_root_and_other_build_are_refused_after_binding(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            registry = unbound_registry(Path(other) / "broker")
            self.addCleanup(registry.close)
            with self.assertRaises(BrokerError) as refused:
                PinnedDirfdVfs(self.pin).bind(registry)
            self.assertEqual(refused.exception.code, "registry_vfs_unavailable")
            with self.assertRaises(BrokerError) as initialized:
                registry.initialize(storage_verified=True, provision=True)
            self.assertEqual(initialized.exception.code, "registry_vfs_unavailable")
            self.assertIsNotNone(registry.failure_code)
            with self.assertRaises(BrokerError) as wrong_root:
                self.vfs.connect(registry._state_directory(), "broker.sqlite3")
            self.assertEqual(wrong_root.exception.code, "registry_vfs_unavailable")
        same_root = BrokerRegistry(self.registry.config, storage_owner=(EUID, EGID))
        self.addCleanup(same_root.close)
        with self.assertRaises(BrokerError):
            PinnedDirfdVfs(replace(self.pin, entrypoint="sqlite3_other_init")).bind(same_root)
        with self.assertRaises(BrokerError):
            self.vfs.connect(self.registry._state_directory(), "../broker.sqlite3")


if not CHILD:
    # The VFS root is process-wide; these run only in the spawned child.
    del PinnedVfsChildTests


class PinnedVfsProcessTests(unittest.TestCase):
    @unittest.skipUnless(BUILT_EXTENSION.exists() or REQUIRED, "dirfd_vfs.so is not built")
    def test_owner_registry_through_pinned_vfs_in_child_process(self) -> None:
        environment = dict(os.environ, SYNAI_DIRFD_VFS_CHILD="1", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v",
             "tests.test_broker_registry_owner_vfs.PinnedVfsChildTests"],
            cwd=REPOSITORY, env=environment, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-6000:])
        self.assertIn("Ran 3 tests", result.stderr)
        self.assertNotIn("skipped", result.stderr)


class PinnedVfsFailClosedTests(unittest.TestCase):
    """Nothing here successfully loads native code into the test process."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        saved = dict(registry_vfs._PROCESS_STATE)
        self.assertNotIn("config", saved, "a real VFS is loaded in the parent process")
        self.addCleanup(lambda: (registry_vfs._PROCESS_STATE.clear(),
                                 registry_vfs._PROCESS_STATE.update(saved)))
        self.registry = unbound_registry(self.base / "broker")
        self.addCleanup(self.registry.close)

    def extension(self, content: bytes = b"not an ELF object", mode: int = 0o600) -> Path:
        path = self.base / "candidate.so"
        path.write_bytes(content)
        os.chmod(path, mode)
        return path

    def pin(self, path: Path, **changes) -> PinnedVfsConfig:
        digest = sha256(path) if path.exists() else "0" * 64
        return replace(PinnedVfsConfig(path, digest, sqlite3.sqlite_version), **changes)

    def assert_refused_and_poisoned(self, selected: PinnedVfsConfig) -> None:
        with self.assertRaises(BrokerError) as refused:
            PinnedDirfdVfs(selected).bind(self.registry)
        self.assertEqual((refused.exception.code, refused.exception.status_code),
                         ("registry_vfs_unavailable", 503))
        self.assertIsNotNone(self.registry.connection_factory)
        # No fallback: initialization cannot open the ledger with SQLite's default VFS.
        with self.assertRaises(BrokerError) as initialized:
            self.registry.initialize(storage_verified=True, provision=True)
        self.assertEqual(initialized.exception.code, "registry_vfs_unavailable")
        self.assertNotEqual(self.registry.trust, RegistryTrust.RECOVERABLE)

    def test_missing_extension(self) -> None:
        self.assert_refused_and_poisoned(self.pin(self.base / "absent.so"))
        self.assertNotIn("poisoned", registry_vfs._PROCESS_STATE)

    def test_digest_mismatch_is_refused_before_loading(self) -> None:
        path = self.extension()
        self.assert_refused_and_poisoned(self.pin(path, extension_sha256="f" * 64))
        self.assertNotIn("poisoned", registry_vfs._PROCESS_STATE)

    def test_sqlite_version_mismatch(self) -> None:
        self.assert_refused_and_poisoned(self.pin(self.extension(), sqlite_version="3.0.0"))

    def test_group_writable_or_symlinked_extension(self) -> None:
        self.assert_refused_and_poisoned(self.pin(self.extension(mode=0o620)))
        link = self.base / "link.so"
        link.symlink_to(self.extension())
        other = unbound_registry(self.base / "other")
        self.addCleanup(other.close)
        with self.assertRaises(BrokerError) as refused:
            PinnedDirfdVfs(replace(self.pin(self.base / "candidate.so"), extension_path=link)).bind(other)
        self.assertEqual(refused.exception.code, "registry_vfs_unavailable")

    def test_unloadable_extension_with_matching_digest_poisons_the_process(self) -> None:
        self.assert_refused_and_poisoned(self.pin(self.extension()))
        self.assertTrue(registry_vfs._PROCESS_STATE.get("poisoned"))
        later = unbound_registry(self.base / "later")
        self.addCleanup(later.close)
        with self.assertRaises(BrokerError):
            PinnedDirfdVfs(self.pin(self.base / "candidate.so")).bind(later)

    def test_binding_after_initialization_or_rebinding_is_refused(self) -> None:
        self.registry.initialize(storage_verified=True, provision=True)
        with self.assertRaises(BrokerError):
            PinnedDirfdVfs(self.pin(self.extension())).bind(self.registry)
        self.assertIsNone(self.registry.connection_factory)
        fresh = unbound_registry(self.base / "fresh")
        self.addCleanup(fresh.close)
        fresh.connection_factory = lambda directory, name: None
        with self.assertRaises(BrokerError):
            PinnedDirfdVfs(self.pin(self.extension())).bind(fresh)

    def test_owner_refuses_a_registry_not_bound_to_the_required_vfs(self) -> None:
        self.registry.initialize(storage_verified=True, provision=True)
        with self.assertRaises(BrokerError) as refused:
            RegistryOwnerServer(
                self.registry, KEY, broker_uid=BROKER_UID, peer_credentials=broker_credentials,
                pinned_vfs=PinnedDirfdVfs(self.pin(self.extension())),
            )
        self.assertEqual(refused.exception.code, "registry_owner_custody_mismatch")
        # The default constructor path is unchanged.
        RegistryOwnerServer(self.registry, KEY, broker_uid=BROKER_UID,
                            peer_credentials=broker_credentials)

    def test_sealed_copy_is_immutable_and_reverified(self) -> None:
        image = b"\x7fELF pinned image bytes"
        digest = hashlib.sha256(image).hexdigest()
        path = self.extension(image)
        vfs = PinnedDirfdVfs(self.pin(path))
        descriptor = vfs._sealed_copy(image)
        try:
            import fcntl

            seals = fcntl.fcntl(descriptor, fcntl.F_GET_SEALS)
            for seal in (fcntl.F_SEAL_WRITE, fcntl.F_SEAL_GROW, fcntl.F_SEAL_SHRINK, fcntl.F_SEAL_SEAL):
                self.assertTrue(seals & seal)
            with self.assertRaises(PermissionError):
                os.pwrite(descriptor, b"X", 0)
            with self.assertRaises(PermissionError):
                os.ftruncate(descriptor, 1)
            self.assertEqual(hashlib.sha256(os.pread(descriptor, 4096, 0)).hexdigest(), digest)
        finally:
            os.close(descriptor)
        with self.assertRaises(BrokerError):
            PinnedDirfdVfs(self.pin(path, extension_sha256="f" * 64))._sealed_copy(image)

    def test_mapping_check_requires_an_executable_mapping_of_the_inode(self) -> None:
        import _sqlite3

        loaded = os.stat(_sqlite3.__file__)
        self.assertTrue(registry_vfs._maps_executable_inode(loaded.st_dev, loaded.st_ino))
        unmapped = os.stat(self.extension())
        self.assertFalse(registry_vfs._maps_executable_inode(unmapped.st_dev, unmapped.st_ino))

    def test_configuration_validation(self) -> None:
        path = self.extension()
        for changes in ({"extension_path": Path("relative.so")}, {"extension_sha256": "ABC"},
                        {"sqlite_version": "3.45"}, {"vfs_name": "x;y"}, {"entrypoint": ""}):
            with self.assertRaises(ValueError):
                self.pin(path, **changes)


if __name__ == "__main__":
    unittest.main()

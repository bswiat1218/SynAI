"""SQL-level fault injection through the test-only dirfd_vfs_faults.so build.

Run in a separate process from test_dirfd_vfs.py: this build registers its own
copy of the process-wide "dirfd_prototype" VFS. Faults are injected in libc
wrappers; nothing touches real storage failure, quotas or privileges.
"""
import contextlib
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
EXTENSION = HERE / "dirfd_vfs_faults.so"
VFS = "dirfd_prototype"
SQLITE_IOERR = 10
GROWTH_LOCK_BYTE = 129


def connect(name):
    return contextlib.closing(sqlite3.connect(
        f"file:{name}?vfs={VFS}", uri=True, timeout=0, isolation_level=None))


@unittest.skipUnless(EXTENSION.exists() or os.environ.get("SYNAI_REQUIRE_DIRFD_VFS") == "1",
                     "build with `make faults` first")
class DirfdFaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.disposable = tempfile.TemporaryDirectory(prefix="test-faults-", dir=HERE)
        cls.root = Path(cls.disposable.name)
        cls.control = sqlite3.connect(":memory:")
        try:
            cls.control.enable_load_extension(True)
            cls.control.load_extension(str(EXTENSION))
            cls.control.enable_load_extension(False)
            cls.root_fd = os.open(cls.root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            cls.registered = cls.control.execute(
                "select dirfd_vfs_root(?)", (cls.root_fd,)).fetchone()
        except Exception:
            cls.control.close()
            cls.disposable.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.control.execute("select dirfd_fault_disarm()")
        cls.control.close()
        os.close(cls.root_fd)
        cls.disposable.cleanup()

    def tearDown(self):
        self.control.execute("select dirfd_fault_disarm()")

    def arm(self, kind, count=-1, error=5, selector=-1, skip=0):
        self.control.execute("select dirfd_fault_arm(?, ?, ?, ?, ?)",
                             (kind, skip, count, error, selector))

    def disarm(self):
        self.control.execute("select dirfd_fault_disarm()")

    def hits(self, kind):
        return self.control.execute("select dirfd_fault_hits(?)", (kind,)).fetchone()[0]

    def assert_ioerr(self, caught):
        self.assertEqual(caught.exception.sqlite_errorcode & 0xFF, SQLITE_IOERR,
                         caught.exception.sqlite_errorname)

    def seed(self, name, mode, rows=1, page_size=4096):
        with connect(name) as db:
            db.execute(f"pragma page_size={page_size}")
            self.assertEqual(db.execute(f"pragma journal_mode={mode}").fetchone(), (mode,))
            db.execute("create table t(x)")
            db.executemany("insert into t values(?)", [(i,) for i in range(rows)])

    def committed(self, name):
        with connect(name) as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone(), ("ok",))
            return db.execute("select count(*) from t").fetchone()[0]

    def test_native_fault_probe(self):
        self.assertEqual(self.registered, (VFS,))
        self.assertEqual(
            self.control.execute("select dirfd_vfs_fault_probe(?)", (self.root_fd,)).fetchone(),
            ("allocation/unlock/munmap/fsync faults OK",))
        probe_names = ("alloc.db", "unlock.db", "retain.db", "unmap.db", "sync.db", "lock.db")
        leftovers = [p.name for p in self.root.iterdir() if p.name.split("-")[0] in probe_names]
        self.assertEqual(leftovers, [])

    def test_fault_controls_reject_invalid_specifications(self):
        for arguments in (("bogus", 0, 1, 5, -1), ("fsync", -1, 1, 5, -1),
                          ("fsync", 0, -2, 5, -1), ("fsync", 0, 1, 0, -1),
                          ("fsync", 0, 1, 5, -2)):
            with self.assertRaises(sqlite3.OperationalError):
                self.control.execute("select dirfd_fault_arm(?, ?, ?, ?, ?)", arguments)
        with self.assertRaises(sqlite3.OperationalError):
            self.control.execute("select dirfd_fault_hits('bogus')")

    def test_rollback_journal_file_sync_failure_does_not_commit(self):
        self.seed("journal-sync.db", "delete")
        with connect("journal-sync.db") as db:
            db.execute("pragma synchronous=full")
            db.execute("begin immediate")
            db.execute("insert into t values(99)")
            self.arm("fsync", selector=0)
            self.arm("fdatasync", selector=0)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("commit")
            self.disarm()
            self.assert_ioerr(caught)
            self.assertGreaterEqual(self.hits("fsync") + self.hits("fdatasync"), 1)
            with contextlib.suppress(sqlite3.Error):
                db.execute("rollback")
        self.assertEqual(self.committed("journal-sync.db"), 1)

    def test_new_journal_directory_sync_failure_does_not_commit(self):
        self.seed("journal-dir.db", "delete")
        self.assertFalse((self.root / "journal-dir.db-journal").exists())
        with connect("journal-dir.db") as db:
            db.execute("pragma synchronous=full")
            db.execute("begin immediate")
            db.execute("insert into t values(99)")
            self.arm("fsync", selector=1)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("commit")
            self.disarm()
            self.assert_ioerr(caught)
            self.assertGreaterEqual(self.hits("fsync"), 1)
            with contextlib.suppress(sqlite3.Error):
                db.execute("rollback")
        self.assertEqual(self.committed("journal-dir.db"), 1)

    def test_wal_commit_sync_failure_reports_error_and_preserves_prior_data(self):
        self.seed("wal-sync.db", "wal")
        with connect("wal-sync.db") as db:
            db.execute("pragma synchronous=full")
            db.execute("begin immediate")
            db.execute("insert into t values(99)")
            self.arm("fsync", selector=0)
            self.arm("fdatasync", selector=0)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("commit")
            self.disarm()
            self.assert_ioerr(caught)
            self.assertGreaterEqual(self.hits("fsync") + self.hits("fdatasync"), 1)
            with contextlib.suppress(sqlite3.Error):
                db.execute("rollback")
        # The commit frame may be durable despite the reported failure; WAL
        # recovery may legitimately replay it, but never corrupt prior data.
        self.assertIn(self.committed("wal-sync.db"), (1, 2))

    def test_shm_allocation_failure_on_open_is_reported_and_retryable(self):
        self.seed("shm-open.db", "wal")
        self.arm("fallocate", error=28)
        with connect("shm-open.db") as db:
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("select count(*) from t").fetchone()
        self.disarm()
        self.assert_ioerr(caught)
        self.assertGreaterEqual(self.hits("fallocate"), 1)
        self.assertEqual(self.committed("shm-open.db"), 1)

    def test_shm_growth_allocation_failure_rejects_transaction_and_retries(self):
        self.seed("shm-grow.db", "wal", page_size=512)
        rows = [(b"x" * 400,)] * 4300
        with connect("shm-grow.db") as db:
            db.execute("pragma wal_autocheckpoint=0")
            self.assertEqual(db.execute("select count(*) from t").fetchone(), (1,))
            self.arm("fallocate", error=122)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                db.execute("begin immediate")
                db.executemany("insert into t values(?)", rows)
                db.execute("commit")
            self.disarm()
            self.assert_ioerr(caught)
            self.assertGreaterEqual(self.hits("fallocate"), 1)
            with contextlib.suppress(sqlite3.Error):
                db.execute("rollback")
        self.assertEqual(self.committed("shm-grow.db"), 1)
        with connect("shm-grow.db") as db:
            db.execute("pragma wal_autocheckpoint=0")
            db.execute("begin immediate")
            db.executemany("insert into t values(?)", rows)
            db.execute("commit")
            self.assertGreater((self.root / "shm-grow.db-shm").stat().st_size, 32768)
        self.assertEqual(self.committed("shm-grow.db"), 4301)

    def test_growth_unlock_failure_latches_the_connection_until_close(self):
        self.seed("latch.db", "wal")
        with connect("latch.db") as latched:
            self.arm("unlock", count=1, selector=GROWTH_LOCK_BYTE)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                latched.execute("select count(*) from t").fetchone()
            self.disarm()
            self.assert_ioerr(caught)
            self.assertEqual(self.hits("unlock"), 1)
            with self.assertRaises(sqlite3.OperationalError) as again:
                latched.execute("select count(*) from t").fetchone()
            self.assert_ioerr(again)
        self.assertEqual(self.committed("latch.db"), 1)


if __name__ == "__main__":
    unittest.main()

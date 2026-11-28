"""Disposable parent-death test; no production entry point imports this."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.test_index_worker import FaultWorker
from synai.web.database import MetadataDatabase
from synai.web.distributed import DistributedRegistry
from synai.web.snapshots import SnapshotStore


database = MetadataDatabase(Path(sys.argv[1]))
store = SnapshotStore(database, DistributedRegistry(database))
with FaultWorker(store, "capture") as worker:
    worker.run(*sys.argv[2:5], "verify", {})

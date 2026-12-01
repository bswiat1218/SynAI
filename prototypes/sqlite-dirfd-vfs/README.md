# Native descriptor-relative SQLite VFS prototype

**Isolated executable prototype, not production acceptance or a sandbox.**
The current implementation supports tested rollback-journal and WAL operations,
including descriptor-relative SHM mapping and locking. It **supersedes the
earlier rollback-only, `iVersion=1` version**. Current file methods advertise
`iVersion=2` and implement all four `xShm*` callbacks. Readonly WAL, disk temporary
files, and multi-database super-journals remain unsupported.

No production Broker or registry adapter is changed. The acceptance matrix
records this prototype as custody-dependent offline evidence, not production
acceptance.

## Build and reproduce

From the repository root:

```sh
make -C prototypes/sqlite-dirfd-vfs test
```

Uses the installed C compiler, `make`, `pkg-config`, SQLite headers, and CPython
3.12 with `enable_load_extension` / `load_extension`. Nothing is installed.
The Makefile selects `python3.12` and checks it against `.python-version` and
the extension-loading capability. It rejects optimized Python because native
tests use assertions, and requires the fault extension rather than skipping
its tests. CI also rejects skipped sanitizer tests and insufficient test
counts. Override the interpreter with
`PYTHON=/path/to/extension-capable/python3.12` when necessary. A Python build
without those SQLite methods cannot run these tests.
The test directory must also be on a permitted ext-family filesystem; a
tmpfs-only sandbox temporary directory cannot run this VFS prototype.

The deterministic CI job pins SQLite 3.45.1; local Python 3.12 validation also
passed with SQLite 3.46.1. SQLite 3.54.1 passes `extend=2` to `xShmMap`, which
this prototype currently rejects, so its WAL tests fail. A statically embedded
`_sqlite3` also lacks the module-file identity used by protected-owner tests.
Neither build limitation is a reason to skip or weaken native checks.

Both extensions use `sqlite3ext.h`'s API dispatch table from the **loading
connection's engine**. They intentionally do not link `-lsqlite3`, which could
register a VFS in a different engine. API pointers are translation-unit-local
to avoid symbol collisions between independently loaded extensions.

The tests really load through CPython, close the loading connection, then open
other CPython connections using `vfs=dirfd_prototype`. The test-only second
extension resolves the VFS through that same engine and exercises its ABI.
No `ctypes` SQLite registration or connection-object layout tricks are used.

Tests use disposable directories **inside this prototype directory**, not
`/tmp`. No containers, privileged actions, kernel quota operations, production
databases, or production paths are used.

### Sanitizer and compiler checks

Using installed GCC and sanitizer runtimes:

```sh
set -eu
PYTHON=/path/to/extension-capable/python3.12
make -C prototypes/sqlite-dirfd-vfs PYTHON="$PYTHON" check-python
make -C prototypes/sqlite-dirfd-vfs -B \
  CFLAGS='-O1 -g -std=c11 -Wall -Wextra -Werror -fPIC -fsanitize=address,undefined -fno-sanitize-recover=all' \
  LDFLAGS='-shared -Wl,-z,defs -fsanitize=address,undefined' all faults
for suite in test_dirfd_vfs.py test_dirfd_vfs_faults.py; do
  ASAN_OPTIONS=detect_leaks=0:abort_on_error=1 \
  LD_PRELOAD="$(cc -print-file-name=libasan.so)" \
  SYNAI_REQUIRE_DIRFD_VFS=1 "$PYTHON" -B -m unittest discover \
    -s prototypes/sqlite-dirfd-vfs -p "$suite" -v
done
make -C prototypes/sqlite-dirfd-vfs -B PYTHON="$PYTHON" test
```

LeakSanitizer is disabled: this run checks native address and undefined-behavior
errors, not whole-interpreter leak freedom. Permanent fd-count tests cover
descriptor cleanup. Both extension translation units are also compiled with
`-std=c11 -Wall -Wextra -Werror -fanalyzer -fPIC -c`, with output objects removed
afterward. This performs GCC analysis rather than only a syntax check.

Historical results before the Python 3.12-only policy: normal-build and
ASan/UBSan runs each passed **19 tests**, with no final sanitizer reports, on
GCC 15.2.0, system CPython
3.14.4, SQLite 3.46.1, and filesystem magic **0xef53**. The sanitizer run initially
found duplicate exported `sqlite3_api` globals; making each dispatch pointer
local corrected this. GCC's analyzer also completed without diagnostics.

## Retained directory-descriptor handoff

Python supplies a **borrowed integer dirfd**, not a pathname. The extension
duplicates it with `F_DUPFD_CLOEXEC`, validates it with `fstat`, and requires:

* a directory owned by the effective UID;
* **no group/world permission bits**, stricter than merely rejecting write bits;
* a usable directory descriptor, not `O_PATH`;
* Linux ext-family filesystem magic `0xef53` (`EXT4_SUPER_MAGIC`, also shared by
  ext2/ext3). Other filesystem types fail closed rather than being qualified
  by inference.

Ownership/private permissions are rechecked during descriptor-relative
filesystem operations. Permission loss makes existing and new operations fail;
unlock and close remain available to release retained authority. These checks
do **not** prevent a malicious same-UID process from changing permissions again.

The duplicate is immutable until process exit. Configuring the same inode is
idempotent; a different inode is rejected. The caller may close its original
fd after successful handoff. The extension requests `SQLITE_OK_LOAD_PERMANENTLY`
so registered callbacks cannot point into unloaded code. One root descriptor
and the extension mapping remain until process exit.

Example in a disposable process:

```python
import os
import sqlite3

# Caller owns path resolution and acquisition of its retained authority.
fd = os.open("/path/to/private-disposable-directory",
             os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
loader = sqlite3.connect(":memory:")
loader.enable_load_extension(True)
loader.load_extension("/absolute/path/to/dirfd_vfs.so")
loader.enable_load_extension(False)
try:
    loader.execute("select dirfd_vfs_root(?)", (fd,)).fetchone()
finally:
    os.close(fd)
loader.close()

db = sqlite3.connect("file:example.db?vfs=dirfd_prototype", uri=True)
assert db.execute("pragma journal_mode=wal").fetchone() == ("wal",)
db.execute("create table t(value)")
db.execute("insert into t values(42)")
db.commit()
db.close()
```

The VFS never opens a root pathname. Tests acquire a dirfd **before** renaming
and replacing its pathname, hand off that fd, close the caller's copy, and
verify database creation stays in the retained directory. Caller-side
`O_NOFOLLOW` protects the final path component, not ancestors; choosing how to
acquire the initial capability is the trusted caller's responsibility.

## File lifecycle and I/O

No default/pathname VFS wrapping, delegation, or default VFS replacement occurs.
Database, main journal, WAL, and SHM files all use
`openat(root_fd, leaf, ... O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK)`. Creation first uses
`O_CREAT|O_EXCL` and mode 0600, never truncating an existing database on open.
Lookup/deletion use `fstatat(..., AT_SYMLINK_NOFOLLOW)` and `unlinkat`.

Only flat ASCII leaf names up to 200 bytes are allowed. Absolute paths,
separators, traversal, leading dots, and reserved sidecar names as main database
names fail. Derived names must fit as well. Symlinks, directories, FIFOs,
and multiply-linked regular files fail. Nonblocking opens avoid waiting on a
FIFO before checking its type.

`pread`/`pwrite` handle interruption and partial transfers. Short reads zero-fill
and return `SQLITE_IOERR_SHORT_READ`. File size, truncation, full/data-only sync,
initial creation directory sync, and requested deletion directory sync are
implemented. The WAL index is volatile and does not require `msync` for durable
commits; WAL durability follows SQLite's WAL file sync protocol. No database
`xFetch`/mmap is offered; `mmap` is used only for SHM.

Readonly rollback databases work. Readonly WAL is intentionally rejected with
`SQLITE_IOERR_SHMOPEN`, rather than invoking a private heap-index fallback.
`immutable=1` and `nolock=1` are rejected. Unknown file-control operations return
`SQLITE_NOTFOUND`, the SQLite contract for an unimplemented control.

## OFD locking and WAL index

Each database connection has separate database and SHM open-file descriptions.
Linux `F_OFD_SETLK` / `F_OFD_GETLK` keep lock ownership separate even within one
process, and closing a peer descriptor cannot release another peer's locks.
No process-wide POSIX-lock fallback is used.

Database locks use SQLite's conventional pending/reserved/shared byte ranges.
Failed exclusive upgrades retain PENDING to block new readers. Unlock and
downgrade release authority even after a detected identity/custody failure.

SHM uses:

* `MAP_SHARED`, read/write mappings of **32768-byte** regions; system page size
  must divide that region size; at most **128 regions** (4 MiB of index mappings
  per connection) are supported. Other sizes/indices fail `SQLITE_IOERR_SHMMAP`.
* SQLite Unix SHM lock bytes **120–127**, shared or exclusive OFD locks, with
  a single kernel operation for exclusive ranges; invalid flags/ranges fail.
* Dead-man byte **128**, held shared for the entire mapping lifetime. An
  exclusive acquisition proves no other live holders before truncating a stale
  index; it is then downgraded to shared. Contention with initialization returns
  `SQLITE_BUSY`, never a fallback to unsafe mapping.
* Prototype-only byte **129** serializes growth: size is re-read under this lock
  before enlargement, preventing a smaller concurrent extension from shrinking
  an already enlarged index. Growth contention returns `SQLITE_BUSY`.
* A sequentially consistent C atomic fence for `xShmBarrier`.
* Unmap releases regions and SHM locks, attempts exclusive dead-man acquisition
  before requested deletion, verifies inode identity, then closes the descriptor.
  A remaining holder prevents deletion. Without delete, the index is retained
  on disk and reinitialized after all dead-man holders are gone.

The supported concurrent population is **this prototype VFS**. Compatibility
with a simultaneous ordinary SQLite Unix VFS opener is not qualified, even
though conventional lock offsets are used. Unnamed temp files, temp/transient
databases, temp/sub/super-journals, delete-on-close files, and VFS-driven extension
loading fail closed. Disk-spilling savepoints/sorts can therefore fail.

## Identity semantics and independent review reconciliation

Database, journal, and WAL reads, writes, truncation, synchronization, and size
queries all compare the retained inode with the descriptor-relative named inode
and require a single link. Database locking and SHM mapping/lock acquisition
check identities as well. Same-process live-file bookkeeping rejects joining a
different inode under an active name. SHM mapping likewise rejects a replacement
inode while another local holder is live.

Main-file records remember opened journal/WAL identities through their close
until deletion. Delete verifies those recorded identities and any still-live
same-name handles before unlinking; successful deletion clears the remembered
identity. SHM deletion uses its retained descriptor directly. Tests replace
DB/journal/WAL/SHM files between operations, exercise the error path and peer
open, then close without restoring the name first: replacement contents survive.

**The review's check-then-use concerns remain real:** `fstatat` plus I/O or
`unlinkat` is not an atomic identity-and-use operation. The checks detect the
tested sequential mutations, not hostile concurrent mutation. Private ownership
and mode are necessary but do not exclude malicious same-UID actors. If such an
actor is in scope, **this prototype is not a suitable authority boundary**.
Mapped index access also cannot report truncation errors safely; external
truncation of live SHM can cause `SIGBUS`. No race-proof or same-UID adversary
claim is made. Cross-process local bookkeeping cannot identify another
process's original inode after malicious namespace substitution.

## Permanent test coverage

`test_dirfd_vfs.py` covers:

* shared-engine registration after loader closure and CLOEXEC root retention;
* DELETE/TRUNCATE/PERSIST transactions, rollback, VACUUM shrink, reopen,
  integrity checks, cross-process locks, and hot-journal crash recovery;
* actual `journal_mode=WAL` returning **`wal`**, two-connection snapshot isolation,
  writer contention, partial passive checkpoint, busy FULL/RESTART/TRUNCATE
  checkpoints with a pinned reader, then successful checkpoint/reset/truncation;
* close of one peer while another writes; last-close WAL/SHM cleanup;
* cross-process WAL writer exclusion and committed/uncommitted crash recovery;
* four independent threaded writers, a pinned snapshot, and a real engine index
  extending beyond the first 32768-byte region;
* DB/journal/WAL/SHM replacement and preservation of foreign replacement files;
  preexisting symlink/hardlink/directory/FIFO rejection and subsequent safe reuse;
* readonly WAL rejection, invalid paths/options, invalid root arguments/fds,
  private-permission requirements and permission loss, immutable root, borrowed
  dirfd closure and root pathname substitution, unsupported extension loading,
  rejected super-journal commit with rollback, and fd counts after errors.

`test_probe.c` verifies the native ABI in the loading engine: short-read
zero filling, invalid offsets, truncation/size/full/data sync, database locks,
shared memory visibility across two descriptors and regions, shared/exclusive
range conflicts, invalid SHM requests, peer-close lock retention, no unlink with
live dead-man holders, stale-index reset after last holder, WAL open/sync/delete,
unsupported file classes, and failure `pMethods == NULL`.

## Remaining limitations

* Native caller-process code is not a sandbox. Trusted callers own SQL policy,
  initial capability acquisition, retained-dirfd lifetime during handoff, and
  connection creation. They can deliberately select another VFS or use ordinary
  filesystem APIs; SQL `synchronous=OFF` and `journal_mode=OFF/MEMORY` are not
  prohibited by this VFS.
* Directory mode/UID checks and sequential identity checks are not adversarial
  same-UID protection. Symlink/hardlink rejection does not repair concurrent
  namespace substitution or direct writes/truncation.
* Only the tested Linux ext-family environment is in scope. Non-ext-family
  roots fail configuration. An ext-family magic match alone is not a complete
  mount/hardware qualification. A conservative 4096-byte sector size is
  advertised without physical-sector discovery.
* Tests cover process-crash recovery, not physical power-loss durability,
  disk-full behavior, exhaustive syscall failure injection, or huge WALs at the
  128-region limit. EOF/mapping/lock failures release resources on close; a
  failed new SHM initialization can leave an orphan index file for safe
  reinitialization, rather than blindly unlinking a possibly shared inode.
* Readonly WAL, multi-database super-journals, disk temp/sub-journals, shared
  cache, fork with live inherited handles, concurrent extension initialization,
  and mixed VFS interoperability are not qualified. A different SQLite API table
  is rejected on extension reinitialization rather than overwriting its dispatch
  pointer. The initial engine's thread-safe configuration is assumed.

## Required authority boundary before registry use

No C-side check can stop an untrusted same-UID writer from mutating the
database inode, replacing a directory entry between check and `unlinkat`, or
truncating a live mapped SHM file. The smallest VFS-preserving target is to run
the one pinned CPython SQLite engine and this registered VFS inside an exclusive
registry-owner process whose non-login UID and private directory ancestry are
independently enforced. Broker, Core and task identities must not be able to
open registry files for write, rename/unlink sidecars, or truncate SHM.

That owner must keep the complete existing registry transaction and recovery
logic (including schema, replay protection, seals, WAL/checkpoint and durable
completion) and expose only bounded, authenticated domain operations over a
protected Unix socket. It must not expose SQL, SQLite connection/cursor objects,
or writable DB/sidecar descriptors. Socket peer credentials alone are not
sufficient if another untrusted process can share the Broker UID. The owner
identity, directory custody, Broker/task denial, and restart recovery must be
independently verified before any registry integration. If those conditions
cannot be enforced, stop and use a separately protected storage-owner service;
do not weaken the same-UID threat model or treat more inode checks as a fix.

No such owner, IPC service, service identity, or production adapter is installed
or implemented here. The prototype remains disconnected from the production
registry.

## Closeout findings relevant to acceptance (matrix unchanged)

Final focused rerun: `make -C prototypes/sqlite-dirfd-vfs test` passed all
**19 tests** in the previous implementation milestone; no VFS C code changed
in the current continuation. The implementation translation unit also passed
a fresh GCC `-fanalyzer` compilation without diagnostics. The previously
recorded full ASan/UBSan run passed the same 19 tests.

* **Executable evidence:** shared-engine registration, retained integer-dirfd
  handoff, descriptor-relative DB/journal/WAL/SHM lifecycle, OFD locking, SHM
  mappings, transactions, checkpoints, process-crash recovery, and sequential
  replacement rejection in the documented private ext-family environment.
* **Conditional assumptions:** the effective UID exclusively controls the
  directory and its files; permission checks enforce private mode but cannot
  prove exclusive same-UID custody. Concurrent users use this VFS, not a mixed
  pathname VFS population.
* **Unmet authority guarantee:** after checking a name's inode, a malicious
  same-UID writer can replace that directory entry before `openat`/`unlinkat`
  or directly modify/truncate a retained or mapped inode. In particular,
  `unlinkat` cannot condition deletion atomically on the previously checked
  inode, and a fresh process cannot infer an older process's original identity
  from a replaced name. Descriptor-relative lookup does not eliminate this
  namespace/authority-lifetime gap. External live SHM truncation can cause
  `SIGBUS`. Sequential replacement tests are not proof against these races.
* **Disposition:** retain this tested custody-dependent prototype as evidence,
  not production-grade hostile-mutation containment or acceptance of a
  race-free descriptor/name boundary. Production integration and privileged
  testing remain unperformed and gated.

Files: `dirfd_vfs.c`, `test_probe.c`, `test_dirfd_vfs.py`, `Makefile`, `.gitignore`,
and this `README.md`. Generated `.so` files/bytecode are ignored; `make clean`
removes them.

## 2026-11-28 Class A repair checkpoint

Newly executed against the retained October 14 extension: the original 19 tests
and one new write-failure test passed (20 tests). The new test restricts only an
owned disposable child with `RLIMIT_FSIZE`, observes `SQLITE_IOERR_WRITE`, and
checks committed-data integrity after both rollback and abrupt process exit in
DELETE and WAL modes. This is actual `pwrite` failure/process-crash evidence,
not ENOSPC/EDQUOT enforcement or power-loss acceptance.

Fresh separate source review identified a second SIGBUS risk independent of
hostile truncation: `ftruncate` establishes logical SHM size but does not
guarantee backing allocation. The current source now allocates each region with
Linux `fallocate` under the existing growth lock before returning a mapping.
Allocation errors return `SQLITE_IOERR_SHMSIZE` without a pointer. An unresolved
growth unlock latches `SQLITE_IOERR_SHMLOCK`; tentative mappings are not published
and later map/lock acquisition cannot reinterpret that failure as success.
Unlock/unmap/close remain available for resource release.

The native probe now receives a borrowed test-root descriptor and checks
allocated blocks **before the first mapped write**, at one and two regions.
The registered probe arity changed from zero to one. Both extensions must be
rebuilt together; an old `test_probe.so` is not compatible with the new test.

**Changed C is IMPLEMENTED_UNTESTED, not accepted.** The current command sandbox
does not expose `/usr/include`, including `errno.h` and `sqlite3ext.h`. An actual
forced `make` rebuild failed; no alternate-path or unsandboxed workaround was
attempted. Current-source compilation, the changed native probe, ASan/UBSan,
GCC analyzer, and allocation/unlock/fsync fault injection remain blocked.
The retained `dirfd_vfs.so` SHA-256 is
`d7f4d4c9db5b06082551cdfceba7f62c9cdcf74c1d8974661dc6240f313922c5`.
Its test passes do not validate these source repairs. Deterministic CI now
includes forced builds and sanitizer/analyzer checks, but was not executed in
this session.

Same-UID namespace mutation and mapped-SHM truncation remain HIGH production
blockers. `fallocate` does not solve identity separation, complete owner IPC,
quota enforcement, or crash/power-loss acceptance. No production adapter was
activated. See [the consolidated run report](../../docs/history/verification/phase-13-verification.md)
and [the original acceptance matrix](../../docs/security/phase-13f-a5-acceptance.md).

## Protected-owner feasibility assessment (offline, 2026-11-27)

**Owner implementation/production activation remains NO-GO pending the
policy/storage identity split and complete owner-boundary design. No owner
module, IPC endpoint, activation path, production adapter, second ledger or
schema change was added.** This assessment does not establish that a compatible
bounded owner transport is impossible.

`test_owner.py` exercises existing domain methods with an in-memory SQLite
fixture. Following focused reviewer correction, the fixture uses the exact
current production DDL for all six tables and indexes, with foreign keys
enabled and ownership/reference checks. It overrides `connect()` and omits
filesystem provisioning, migrations, recovery, seals and durability checks.
Its single slot has valid `QuotaSlot` metadata; the configuration is not a
validated deployment. It is **not** an owner implementation, isolation or
storage/durability-compatibility proof. The corrected evidence is:

* Direct Registry-domain calls accept opaque `result_json` (including non-JSON
  strings) and container evidence larger than 2 MiB. There is no separate
  method-level string cap on these fields; SQLite limits and the production
  registry's 512 MiB storage ceiling still apply. The tests demonstrate API
  admission, **not** that the current BrokerService generates oversized values.
  `complete_operation()` returns `None`; its subsequent history query returns
  the stored value intact. This is not an oversized mutation-response proof.
* A Registry-level lifecycle model accumulates **513 removed container/task
  records through sequential reuse of one configured slot**, with
  `max_active_tasks=1`. Real Registry authorization/signature, transition,
  reservation, removal, pending-release and release methods are used; simulated
  cleanup evidence does not establish actual runtime termination. Ownership
  and foreign-key checks pass throughout, and the in-memory DB remains below
  the production size ceiling. `container_records()` returns the complete
  historical collection without a paging argument or SQL limit. Historical
  growth is distinct from the bounded concurrently assigned inventory; it is
  not a claim of infinite growth despite the storage ceiling.
* Fixed inventory responses are **not unbounded merely because they lack
  pagination**. Valid configuration permits at most four quota slots; the
  required six non-task storage roles plus task-slot roles are fixed by policy.
  Slot configurations, pending releases and the assigned-task set selected by
  `quarantine_all_for_storage_loss()` must retain those reachable bounds.
  The earlier 60,000-assigned-slot fixture violated valid configuration and
  has been removed; its oversized quarantine-response claim is withdrawn.
* The 2 MiB comparison is the existing Broker **request** ceiling
  (`MAX_REQUEST_BYTES`), not an approved owner-response limit. Historical
  collection growth and opaque-value admission require a complete transport
  and resource-budget design; they do not independently prove infeasibility.
* Existing `_verify_sidecar()` requires `config.service_uid/service_gid`, while
  `_identity()` checks the effective filesystem owner. Simply assigning a
  distinct storage-owner UID fails the existing sidecar check; changing the
  policy's service UID also changes `_policy_digest()` and invalidates the
  existing seal. A modeled distinct-owner check produces
  `registry_identity_mismatch` (503). No identity was provisioned or changed.
* Production `connect()` still opens the `/proc/self/fd/...` pathname using
  ordinary SQLite. There is no injectable, owner-local pinned-engine
  connection factory preserving that entire persistence boundary.

Before implementation can claim complete compatibility, resolve the bounded
result/evidence and historical collection contract, preserving fixed inventory
bounds: specify either compatible bounded streaming/reassembly with finite
aggregate/time/memory budgets, or an explicitly
approved API change with pagination and hard value/row limits. Also specify
how owner filesystem identity is separated from the existing Broker policy
identity without silently changing historical seal/adoption authority. These
are prerequisites for the complete owner boundary, not reasons to expose an
arbitrary-SQL endpoint, truncate responses, copy only some Registry operations,
or cap replies after committing and declare compatibility.

Newly executed command from repository root:

```sh
TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -B -m unittest discover \
  -s prototypes/sqlite-dirfd-vfs -p test_owner.py -v
```

The earlier **10-test** results included the now-withdrawn unreachable fixture
and are superseded by the corrected focused rerun: **8 tests passed in
1.004 s**; `git diff --check` also passed. The interpreter used for that
historical run was CPython **3.14.4**, SQLite **3.46.1**, and exposed both
extension-loading methods.
A disposable child genuinely loads the **existing ignored `dirfd_vfs.so`**,
hands off a borrowed dirfd, closes its loading connection, then performs a
WAL transaction and integrity check through the named VFS in the same engine.
This proves the available loading prerequisite, not full Registry/VFS
compatibility or a fresh C build. No C source, Makefile, parent-owned
`test_dirfd_vfs.py`, service, quota syscall, installation, privilege, identity
or existing file mode was changed.

The existing loaded extension's SHA-256 at revalidation was
`d7f4d4c9db5b06082551cdfceba7f62c9cdcf74c1d8974661dc6240f313922c5`.

Unimplemented gates: complete owner-domain API and strict bounded framing;
peer-credential authentication before framing; serialized owner
transactions/durable acknowledgments; independently reviewed error/row
compatibility; protected socket custody; separate non-login owner identity and
Broker/task write denial; owner restart, quota/filesystem and physical durability
qualification. No production/shared-UID activation exists. Same-UID loading and
hypothetical UID models are not isolation evidence.

Final behavioral prerequisite rerun: **7 tests passed in 1.044 s**, after
removing a source-string assertion that did not test behavior and deriving the
child fixture temp base from the repository location. The earlier 8-test result
is retained above, not overwritten. Separate focused source reviews are recorded
in the consolidated report; neither independent-model identity nor live
isolation/durability acceptance was established. Repeated native cleanup failure
still needs fault injection: reachable `xShmUnmap`/`xClose` does not establish
successful physical release when `munmap` itself keeps failing.

## Owner domain IPC implemented (Class A, not activated, 2026-11-28)

**2026-11-29 correction:** deterministic owner-IPC tests reproduced that an
authenticated Broker peer could submit fabricated physical-cleanup evidence.
Both owner-proxy slot release and reconciliation finish now refuse until
independent cleanup custody is available. Peer claims of worker completion
or terminal container/task custody, container reservation/binding and
reconciliation-evidence settlement also refuse; owner-clock authority and
unresolved-operation fences remain fail-closed. The historical API-compatibility
and lifecycle results below predate those refusals and do not establish physical
termination or release authority. The changed protected-owner/VFS fixture has
not been rerun in a trusted native environment on this diff.

This supersedes the "unimplemented gates" list above only for the items that
were actually implemented. The text above is kept as history.

[`synai/broker/registry_owner.py`](../../synai/broker/registry_owner.py) now
provides:
- the complete owner-domain API used by the Broker;
- strict bounded framing;
- peer-credential authentication before any framing;
- a mutual HMAC handshake;
- serialized owner transactions;
- typed error/row compatibility.

`BrokerRegistry` gained a separate `storage_owner` custody identity. Tests:
`tests/test_broker_registry_owner.py`, 27 passed. Evidence and limits are in
the A.5 acceptance section "Protected registry owner IPC and crash-surviving
supervision (Class A)".

The owner still opens the ledger through Python's standard `sqlite3`. Loading
this reviewed VFS inside the owner is pending the current-source C rebuild,
which is blocked.

Still unimplemented:
- protected socket/key custody;
- a separate non-login owner identity, with Broker/task write denial;
- owner restart, quota/filesystem and physical durability qualification.

The tests simulate the Broker identity in a single UID. They are protocol and
compatibility evidence only, never isolation evidence.

## Fault build and owner binding (Class A, local commit `d94bd60`)

**Fault build.** `make faults` builds the test-only `dirfd_vfs_faults.so`
(ignored by Git). It links the unmodified `dirfd_vfs.c` with `test_faults.c`
using `-Wl,--wrap` for these libc calls:
- `fallocate`/`fallocate64`;
- `fsync` and `fdatasync`;
- `fcntl`/`fcntl64`, intercepting only OFD unlocks;
- `munmap`.

It registers SQL controls (`dirfd_fault_arm`, `dirfd_fault_disarm`,
`dirfd_fault_hits`) and the C probe `dirfd_vfs_fault_probe(root_fd)`, all
direct-only.

`make test` runs `test_dirfd_vfs.py` and `test_dirfd_vfs_faults.py` in separate
processes, because VFS registration is process-wide. The fault suite skips
unless the build exists. With `SYNAI_REQUIRE_DIRFD_VFS=1` it fails instead of
skipping.

**Fix in `dirfd_vfs.c`.** A failed `munmap` in `xShmUnmap` now keeps the region
and latches `SQLITE_IOERR_SHMMAP`, so later unmap/close calls retry it. It is
never reported as released or reissued. Before this fix, the pointer was
cleared even when the unmap failed.

**Binding into the registry owner.**
[`synai/broker/registry_vfs.py`](../../synai/broker/registry_vfs.py) loads a
digest- and version-pinned build of this extension from a sealed memfd into
`RegistryOwnerServer`'s registry. The binding is explicit; nothing uses it by
default. The test
[`tests/test_broker_registry_owner_vfs.py`](../../tests/test_broker_registry_owner_vfs.py)
copies the built `.so` to a private 0500 file and pins its digest.

**Verification status.**
- The changed C code and `test_faults.c` are **not compiled locally**, because
  the sandbox has no `/usr/include`. They are first exercised by the CI
  `deterministic-native` job on a pushed commit.
- The owner path was verified locally only against the retained October 14
  binary.

The fault-case table, evidence and limits are in the
[A.5 acceptance section](../../docs/security/phase-13f-a5-acceptance.md#pinned-vfs-inside-the-owner-and-native-fault-coverage-class-a).

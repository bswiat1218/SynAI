# Phase 13F-A.5 acceptance inventory

## Campaign 1 incident progress (2026-10-17)

Operator-reported P1B evidence: manually executed on `home-server` as `luser`,
exit status 0 with `P1B COLLECTIONS COMPLETE`. Supported REST collection
inventory returned one project (`default`), zero instances (containers and VMs),
zero storage pools, zero images, one default profile, and ten network interfaces,
including Docker bridges. No pool-volume queries were required.

P1B succeeded as logical collection inventory only. The raw terminal output has
not been independently acquired or retained in this repository. Network managed
status, external consumers, snap/service dependencies, residual data custody,
removal-hook effects and durable host-security restoration remain unresolved.
P1A previously failed at non-interactive sudo authentication without inspecting
protected state; it was not retried. Campaign 1 Stage A is not accepted, and no
LXD removal, host security mutation or VM preparation is authorized by this entry.

**Stage A first missing prerequisite (assessed 2026-11-28; the note above is
unchanged).** No later decision is recorded.

Stage A review needs both P1A protected-state inventory and retained raw P1B
output. P1A comes first in dependency order: it inspected nothing. Neither
P1A's exact command set nor any P1A/P1B output is retained in this repository
or its agent refs; a search of all refs found only this note and later
citations of it.

**Required operator action.** Run P1A once, read-only. It has to be performed
by the operator directly on `home-server`, which is this workstation, as
`luser`, in the operator's own interactive terminal, entering sudo
authentication interactively. It must not be run through Copilot: the agent
sandbox blocks sudo, and the agent must not hold credentials.

- Use the original P1A command set without modification. If it is no longer
  available, recording that exact command set for review becomes the first
  prerequisite, before anything runs.
- In the same session, rerun P1B unprivileged, so that both outputs share one
  boot ID.
- No mutation, retry with alternate privilege, or LXD/snap/network/security
  change is included.

**Evidence to retain**, outside the repository in an operator-only directory
(mode 0700):

- The exact P1A and P1B scripts.
- Complete raw stdout/stderr and the exit status of each.
- UTC start and end times.
- `hostname`, `/proc/sys/kernel/random/boot_id`, `uname -r` and the sudo
  identity.
- A SHA-256 of every file.

Record only the paths and hashes in this ledger.

**What it unlocks.** Only a Stage A acceptance review of the six unresolved
items:
- network managed status;
- external consumers;
- snap/service dependencies;
- residual data custody;
- removal-hook effects;
- host-security restoration.

Any item the output does not answer stays open. It does not unlock LXD
removal, host-security mutation, VM target selection or provisioning
(qualification Campaign 1 below). Each of those needs separate explicit
approval after the review.

This is the authoritative A.5 acceptance matrix. Offline code, test models,
independently acquired native evidence and production acceptance are different
states. No row can be promoted by a mock, policy value, successful parser, quota
query alone, requested termination or review opinion.

Baseline: `1e929aa0aedef6520f0d56d89f120593b7b7bdae`, clean before this program.
Architecture and existing corrections are documented in
[Phase 13F-A](../phase-13f-a-sandbox-broker.md). This document does not authorize
live quota, runtime, service, privilege, VM or storage operations.

Current integration baseline: `91aed9174347ced528afb1e8088ac02e571f6a15`
("Phase 13F-A.5 Autopilot"), clean worktree/index at campaign start.
Category 1 (integration code A1-A6) is authorized; VM preparation and all live
kernel/runtime/destructive operations remain separately gated.

Category 1 continuation baseline: `fe6842caeb745fce54ef8dcb4dd6088e8ca2faee`
("Phase 13F-A.5: Real Integration and Acceptance Campaign"), clean worktree and
index. The earlier eight-file transport change set is already incorporated in
this history; it was not present as unstaged work at continuation start.

Category 1 offline-implementation baseline: `cbe4cfb2c9578466edb5ccbb061d32146a38029d`
("Phase 13F-A.5 Category 1 Continuation: Unblock Real Integration"), clean
worktree and index before this task.

Category 1 A1 feasibility status (read-only inspection, no Podman invocation):
installed Podman 5.7.0 documentation describes `--mount` `src`/`source` as a
bind mount source spec and `--preserve-fd`/`--preserve-fds` as descriptors passed
to the container process (the numbered-FD form is documented for `crun`). These
are not an interface for the runtime to consume an already-open FD as mount
source authority. No installed source or authoritative interface establishes
that handoff or independent destination-object verification before workload
start. The runtime branch remains blocked and fail-closed.

Workspace decision status: the user approved Option B as the target for offline
implementation. Bounded descriptor-backed snapshot import, provenance-bearing
staging, bounded artifact export, and a fake-only ordered lifecycle model are
implemented and tested below. No Podman runtime adapter or production
execution authorization was added. The installed Podman 5.7.0 `cp` manual
describes running or stopped containers but does not establish support for
created-but-never-started containers; its `mount` manual returns a path but
does not establish pre-start-to-start identity continuity or quota attribution.
No Podman command or container was invoked. Exact copy/rootfs lifecycle,
storage-root isolation, mount continuity, and quota attribution remain
NO-GO/acceptance requirements. See the
[implementation-ready workspace design](phase-13f-a5-workspace-architecture-decision.md).

## Matrix

**2026-11-29 owner-IPC correction:** a deterministic in-memory registry test
showed that an authenticated Broker peer could fabricate cleanup evidence.
The non-activated owner proxy now refuses both normal slot release and
reconciliation finish until independent physical custody is established.
Historical owner-IPC compatibility results predate this refusal; the existing
VFS build results and all live NO-GO classifications are unchanged.
An uncertain Broker operation also blocks inspection-based absence claims,
cleanup and registry slot release; this does not prove exclusive Broker-instance
ownership or physical worker termination across a crash.
The owner proxy now refuses peer assertions of worker completion and terminal
task/container custody, unverified container reservation/binding and removal
evidence, and uses its own clock for time-limited authority.
The shared registry fences overlapping ordinary operations and the staging
worker checks cancellation and deadlines between mutations. Pending or
inconclusive Broker cleanup and inspection also retain durable custody fences
across restart. Legacy pending releases acquire uncertain custody before
quarantine, and slot reuse checks unresolved historical workers. These are
deterministic refusal semantics, not independently observed termination,
exclusive instance ownership or live acceptance.

Current-run classifications below refer to the 2026-11-28 Class A continuation;
earlier OFFLINE_VERIFIED descriptions remain historical evidence unless
explicitly rerun. Every live column is still LIVE_EVIDENCE_REQUIRED /
EXTERNAL_APPROVAL_REQUIRED. The [consolidated verification report](../development/phase-13-verification.md)
records exact tests, failed attempts, review and blockers without another A.5
ledger. No row is production accepted.

| Requirement | Existing implementation reused | Offline status / remaining work | Independently required live evidence | Production blocker |
|---|---|---|---|---|
| Native quota / ABI | [ABI](../../prototypes/quota-inspector-abi/README.md), sealed native read-only adapter | Current: COMPLETE_VERIFIED typed dispatch/compile-fail/refusal semantics; BLOCKED C header and native inventory fixtures. CATEGORY1_CODE: isolated callable typed x86_64 `quotactl_fd` wrapper; deterministic dispatch tests and non-invoking link test; no production wiring | Separately approved GETQUOTA/GETINFO against qualified descriptors/kernel and independently trusted evidence | Native backend unavailable |
| Trusted inventory | Bounded CandidateInventory, complete-policy digest, sealed attestation | Current: IMPLEMENTED_UNTESTED / BLOCKED root-owned-ancestry fixtures; 4 native unit failures, no bypass. Historical OFFLINE_VERIFIED loader-to-validator handoff: fixed-path `/etc/synai/quota-inspector/inventory.json` acquisition uses safe `openat2`, validates root-owned non-writable ancestry, exact source owner/mode, bounded single-link regular file, pre/post/reopen identity and per-request freshness. Handoff binds full policy digest and generation; source `OwnedFd` moves into the shared worker descriptor lease and is retained through cancellation until confirmed worker completion/reap. Disposable-root seam is cfg(test) only. This does not authenticate against a same-owner adversary. | Operator-protected installation, actual path/ancestry ownership and deployment source lifecycle; independently acquired filesystem UUID/mount/namespace and project evidence | Native inspection and trusted attestation remain unavailable; source loader only yields a candidate |
| Descriptor/mount/namespace/UUID | Native owned descriptors/pre/post checks; Broker Directory/openat2 | Current: COMPLETE_VERIFIED Broker deterministic resolution; IMPLEMENTATION_MISSING native storage identity acquisition. Broker path-resolution checks exist; source loader pins only the fixed policy file. It does not acquire storage-root descriptors or assert filesystem UUID/mount/namespace/project identity | Qualified storage FD/namespace correspondence, project identity, replacement/remount detection | Native filesystem identity acquisition unavailable |
| Existing-file charging | Native listed-file checks; Broker bounded recursive per-file verification | Current: COMPLETE_VERIFIED deterministic traversal/project-refusal semantics; inode-reuse ambiguity in one test repaired without weakening checks. Existing tests reused; acquisition/traversal contract below; no redundant native enumerator | Actual project attributes/charging of all existing files | Kernel charging not accepted |
| Configuration / write denial | Checked counters, explicit configuration state, exact caps | Current: COMPLETE_VERIFIED decoder/model negatives only; LIVE_EVIDENCE_REQUIRED. Decoder reused; acceptance-test campaign specified below, not executed | Independent active enforcement and separately approved destructive sparse/concurrent byte/inode exhaustion | No empirical enforcement evidence |
| SQLite VFS | Single registry ledger, DB/sidecar/seal/marker pins and lifecycle checks | Current: CI_VERIFIED current-source VFS, injected fault suite, analyzer, ASan/UBSan and pinned-VFS owner compatibility on run 46099909816; OFFLINE_VERIFIED only, not activated ([evidence](#pinned-vfs-inside-the-owner-and-native-fault-coverage-class-a)). Historical status at `d94bd60` (2026-11-28): OFFLINE_VERIFIED (not activated) explicit pinned-VFS binding inside `RegistryOwnerServer`'s registry, exercised through owner IPC on the retained Oct 14 binary only; IMPLEMENTED_UNTESTED munmap-failure repair and allocation/unlock/munmap/fsync fault build, then awaiting CI. Prior: IMPLEMENTED_UNTESTED SHM allocation/terminal-unlock source repairs; BLOCKED C rebuild, sanitizer/analyzer/fault injection; OFFLINE_VERIFIED (not activated) protected-owner domain IPC and storage-owner/policy identity split ([evidence](#protected-registry-owner-ipc-and-crash-surviving-supervision-class-a)); LIVE_EVIDENCE_REQUIRED / EXTERNAL_APPROVAL_REQUIRED actual distinct owner UID, socket/key custody and pinned-VFS engine inside the owner. Earlier status: IMPLEMENTATION_MISSING complete protected owner IPC/identity split. Actual write-failure/rollback/crash tests passed on retained old binary; 7 behavioral production-schema owner prerequisite tests passed, not service acceptance. OFFLINE_PROTOTYPE only: same-engine CPython registration; descriptor-relative DB/journal/WAL/SHM, OFD locks, multiple connections/processes, transactions, checkpoints and process-crash recovery. Independent review confirms a HIGH-severity authority-boundary defect under hostile same-UID access: name replacement races and direct DB/SHM mutation/truncation (including possible SIGBUS) are not blocked by inode checks or OFD locks. No VFS code check can constrain a process with the same filesystem authority. Prototype remains disconnected; no production adapter. Smallest target is the same pinned SQLite/VFS inside an independently protected registry-owner process, with domain-specific authenticated Broker IPC and exclusive owner access; the actual owner UID/MAC boundary must be independently enforced before any use. | OS-enforced distinct non-login owner identity and protected ancestry/ACL/mount custody; complete owner-side registry RPC preserving schema/transaction/replay/recovery behavior; hostile Broker/task cannot write/open/truncate DB/WAL/SHM; power-loss, callback/concurrency, filesystem identity and quota evidence | NO-GO until identity separation is actually provisioned and independently verified; ordinary SQLite or extra VFS checks under a shared UID do not remediate |
| Runtime workspace source and rootfs identity | Descriptor/allocation checks and unconditional refusal | Current: COMPLETE_VERIFIED tested publication/collision/deadline/500-change semantics; SECURITY_REVIEW_REQUIRED final exceptional ownership repairs; live adapter BLOCKED. OFFLINE_VERIFIED for tested importer/exporter semantics: exact snapshot/project/task/snapshot-digest/lease-generation provenance; bounded descriptor-relative import into separate immutable and writable trees; private publication only after verification; partial imports remain unpublished; bounded provenance-bearing changed-file artifacts; collection requires durable completion, exact recorded container ownership and verified termination. Fake lifecycle model permits only ordered evidence and never authorizes execution. A distinct live project-generation claim is not supplied by the current snapshot contract. Podman 5.7.0 manuals leave created-state `cp` and pre-start rootfs continuity unproven. See [workspace design](phase-13f-a5-workspace-architecture-decision.md) | Authenticated source snapshot and generation freshness at real authority boundary; created-but-never-started copy semantics; independently observed container-rootfs identity, upper/work and all writable-domain quota attribution; identity continuity through start; real termination and bounded export | Runtime launch refusal remains; fake adapter evidence is never sufficient; any identity/storage uncertainty is NO-GO |
| Podman storage | Strict TOML/digests/environment/report/layer/path policy | Current: COMPLETE_VERIFIED deterministic policy/rejections; IMPLEMENTATION_MISSING qualified observer; live runtime BLOCKED. Existing parsers/rejections reused; offline design requires per-task graph/run roots or equivalently proved isolation, project quota ID/inheritance, and accounting for every writable path. No runtime invocation or storage reconfiguration authorized | Version-qualified graph/run/overlay/layer/scratch/tmpfs/log/config observer; actual filesystem UUID/mount/project-ID/inheritance and byte/inode quota enforcement | runtime_storage_acceptance_pending; shared/unattributed writable storage is NO-GO |
| Aggregate storage | Unique domain accounting, remaining entitlement, watchdog reserves | Current: COMPLETE_VERIFIED exact-threshold/domain/remaining-entitlement tests; policy values unchanged | Continuous observed capacity under complete workload and metadata pressure | Trusted live capacity/enforcement missing |
| Exact containment | Exact record/ID/image/labels; inspect/stop/kill/inspect/absence; single-flight | Current: COMPLETE_VERIFIED deterministic event-order/failed persistence/single-flight/recovery tests; live runtime BLOCKED | Independently verified exact-ID stop/absence and preserved state on failure | Runtime unavailable; unresolved is not stopped |
| Supervisor / crash recovery | Native retained leases/terminal latch; Broker owned threads/children/reconciliation | Current: COMPLETE_VERIFIED tested owned preparation cancellation/error joins and fixture supervision; OFFLINE_VERIFIED (not activated) crash-surviving journaled supervisor with gated start, pidfd exact identity, lease-proven release and restart reconciliation ([evidence](#protected-registry-owner-ipc-and-crash-surviving-supervision-class-a)); LIVE_EVIDENCE_REQUIRED cgroup v2 descendant containment, reboot/power-loss and same-environment VM evidence. Earlier status: SECURITY_REVIEW_REQUIRED final repairs; IMPLEMENTATION_MISSING crash-surviving native supervisor. Broker child cleanup refuses handles outside its owned-child set; ordinary child kill/reap, foreign handle and same-PID/different-instance refusal, unknown child after supervisor-instance restart, late spawn and interrupted cleanup are exercised. Native `WorkerLease` remains a test-only model. Inventory source `OwnedFd` follows the descriptor-set lease retained by async worker ownership through request cancellation; historical tests verify it remains open until the worker lease releases it. No restart-durable ownership exists. | Independent supervisor, exact process identity across restart/reboot, physical completion/reaping/cleanup and retained ownership across Broker failure; ordinary child reaping does not prove uninterruptible-work completion | Adapter completion promise and crash-surviving ownership not qualified |
| Privilege/confinement | Broker zero-effective-capability/identity checks, restricted arguments | Current: COMPLETE_VERIFIED MODEL_ONLY negative contracts; deployed confinement BLOCKED. Untrusted effective-capability/identity/groups/no-new-privileges/seccomp/LSM requirements and negative checks | Dedicated identities; reviewed helper permissions, seccomp/LSM and deployed effective state | Helper/deployment confinement unaccepted |
| Broker authorization/readiness | Claims/leases/fencing/replay, registry/seals/quarantine/watchdog | Current: COMPLETE_VERIFIED deterministic F1-F5/R1-R6/C1-1 controls and real-loopback CLI fixture. Ambient proxy routing corrected only in fixture clients; preparation error/quarantine handling changed; no production gate relaxed | All preceding gates plus independent security acceptance | All existing refusals preserved |

Each live requirement is `INTEGRATION_PENDING` and, when provisioning, privileges,
quota writes or runtime execution are needed, `PRIVILEGED_APPROVAL_REQUIRED`.
Tests of candidate validators/lifecycle models are `MODEL_ONLY`, even when passing.
An implementation is `OFFLINE_VERIFIED` only for its explicitly tested semantics.

## Category 1 implementation record

Category 1 was the only live authorization used in this campaign. The following
implementation and validations occurred; they are not real kernel/runtime
acceptance:

- Added a minimal libc `syscall()` transport in the separate ABI crate for only
  `GETQUOTA` and `GETINFO`, with fixed syscall number 443, unsigned arguments,
  fixed GETINFO ID zero, initialized 8-byte-aligned output and immediate errno
  capture. Unsafe declarations/calls are confined to the ABI transport module;
  the native validator still forbids unsafe and does not depend on or call it.
- Added deterministic internal dispatcher tests for exact fd/command/id/size,
  raw status, malformed size and invalid decoded evidence. Unit-test calls to the
  public real entrypoint panic before dispatch. The integration link smoke test
  takes the function address only; it does not call it. No test or command issued
  a quota syscall.
- Focused independent ABI boundary review found no significant remaining issue.
  Its initial documentation finding was corrected. No independent kernel/privilege
  acceptance was performed.
- Mount handoff feasibility checked from installed Podman 5.7.0 documentation and
  package state only. The docs describe pathname bind sources and FD passthrough
  into the workload; `crun` is absent. This does not establish descriptor-bound
  mount source resolution, so the runtime branch remains blocked, fail-closed.
- Initial SQLite investigation: CPython 3.12.11 reports SQLite 3.46.1; `_sqlite3` has ELF NEEDED
  `libsqlite3.so.0`. The resolved system library is 3.46.1-9ubuntu0.3, SHA-256
  `4633a4be13fdf05cb0f859e04fb06077a1fe30a90e405721a23873bd1f3d88a8`; current
  `_sqlite3` extension SHA-256 is
  `8a8ac76ba4d4a8652ccd316ec77fb778756d9f45fea6ea8fb8b88239d0e8f76a`.
  The installed header exposes 18 `sqlite3_io_methods` callbacks and 16 VFS
  callbacks. Python registry source depends on Connection execute/executescript,
  row factory, transaction state/context, commit/rollback/close; Cursor iteration,
  fetchone/fetchall, rowcount; `sqlite3.Row` name/index behavior; and sqlite3
  exception subclasses. Existing durability uses WAL, synchronous=FULL,
  `wal_checkpoint(TRUNCATE)`, sidecar identity checks, sealing and a dirty marker.
  At that investigation point, no VFS implementation demonstrated the complete
  callback set or WAL/SHM semantics. The later isolated prototype below now
  demonstrates selected DB/WAL/SHM operations, but not the full registry contract
  or durable behavior. Therefore the Python registry adapter was **not changed**.
- An attempted standalone direct-child owner prototype was removed after review
  identified abandonment and stale-identity weaknesses. The existing tested
  sticky terminal latch and test-only ownership model remain; no unsafe or
  inadequately owned process supervisor was retained.
- Newly executed ABI checks: 25 unit tests, 1 installed-header C integration,
  1 non-invoking transport link integration, 15 compile-fail doctests; locked
  offline debug/release builds, formatting, warnings-denied Clippy all pass.
- Newly executed native checks after removal of the rejected prototype: 51 unit
  tests, 1 non-test unavailable integration, 8 compile-fail doctests; locked
  offline debug/release builds, formatting and warnings-denied Clippy pass.
- The existing Python/Broker suites were not rerun because no Python registry,
  Broker/runtime source or behavior was changed. Historical suite results above
  remain historical.

Category 1 has not achieved full Stage A: deployment-qualified trusted inventory,
complete filesystem/project identity acquisition, physical supervisor ownership
across Broker/supervisor death, production-grade VFS authority, and runtime
storage/mount evidence remain blocked. A compiled low-level syscall transport
alone grants no observation authority. All 13 acceptance rows and production
refusals remain intact.

## Category 1 continuation results

The absolute `$HOME/.cargo/bin/cargo` and `rustc` tools were present and used.
No toolchain or dependency was installed. Native test fixtures run only in
disposable temporary roots; the production inventory source path remains fixed.

### Native SQLite prototype

Added [the isolated dirfd VFS prototype](../../prototypes/sqlite-dirfd-vfs/).
Loading its extension through CPython `sqlite3`, registering the named VFS
through the extension API table, then opening a separate CPython connection with
that VFS proves registration and SQL execute through the same engine; this is
stronger than matching version strings. The prototype uses descriptor-relative
database and rollback-journal open/create, initialized short reads, bounded
pread/pwrite-style I/O, truncation, fsync, directory sync after creation,
Linux OFD byte-range locks, and fail-closed path/file checks. Tests cover
rollback/commit/reopen, multiple and cross-process connection lock exclusion,
hot-journal process-crash recovery, truncation, directory replacement,
symlink/hardlink/special-file rejection, URI/path rejection, unsupported
extension/multi-database operations and descriptor cleanup. Process-crash
recovery is not power-loss durability proof.

The current isolated prototype supports tested WAL/SHM operations, OFD locking,
checkpoints, DB/journal/WAL/SHM replacement detection and cross-process crash
recovery. Its registered methods and SQL operations use the same SQLite engine,
established by loading the extension through CPython and then opening separate
CPython connections with the registered VFS—not by matching version strings.
The Python registry adapter, schema and durable ledger remain unchanged.

Independent security review confirmed a **HIGH** authority-boundary defect
against a hostile same-UID process. The C code checks inode identities between
operations, but those checks cannot prevent concurrent namespace replacement,
same-inode writes, or direct SHM truncation. Because SQLite later dereferences
its `MAP_SHARED` SHM pointers without VFS callbacks, external truncation can
cause `SIGBUS`; additional callback checks or a different C/Rust implementation
cannot make that asynchronous mutation safe. The existing tests demonstrate
between-operation detection, not atomic prevention.

The narrowest architecture preserving this prototype is: keep one pinned
CPython SQLite engine and its registered dirfd VFS in an exclusive registry
owner process; place all registry files and sidecars beneath an owner-only,
operator-protected directory; ensure Broker, Core and tasks have no write/open-
for-write/truncate authority; and expose only bounded domain RPCs over an
authenticated Unix socket. Keep schema, one durable ledger, transaction
boundaries, replay checks, seals, WAL/SHM locking, checkpoint and recovery inside
that owner. Do not expose SQL, connection objects, or writable descriptors.
The existing storage-inspector socket framing/peer-credential code is protocol
prior art, not an existing registry service.

**Current status is NO-GO, not remediated.** No code-level VFS patch can secure
the database while a hostile same-UID writer remains. A second process sharing
that UID is not separation. Implementing a local socket model now would not
prove the required OS identity boundary and would add a competing partial
registry authority; therefore no such service or production adapter was
created. Actual non-login owner identity, protected ancestry/ACL/mounts and
Broker/task denial must be provisioned and independently verified inside the
approved VM before any owner RPC or VFS can be used. If that separation cannot
be enforced, the minimum alternative is a separately protected storage-owner
service with the same narrow domain API, not a weaker VFS check. Full Python
registry compatibility, callback/concurrency, power-loss durability and
exhaustive failure injection remain acceptance requirements. See the prototype
README for exact VFS behavior.

### Protected inventory acquisition

Added a fixed-path native loader using Rustix's safe `openat2` API and owned
descriptors. It rejects symlinked ancestry/source, validates root-owned
non-writable ancestry and exact configured root/file ownership and modes, checks
regular-file/single-link/size bounds, reads via the pinned FD, compares
before/after and path-reopened identity, checks request freshness, and parses
the immutable policy candidate. A descriptor remains retained in the result.
Only the unit-test build accepts a disposable root. `inspect_configured` now
transfers the acquired candidate into the existing sealed validator, which
rechecks policy digest, inventory generation and pinned source identity. The
source `OwnedFd` is then part of the shared `DescriptorSet` lease passed to
pending quota work; a request cancellation or owner drop does not release it
until the worker releases that lease after completion/reap. A new unprivileged
test unlinks the source after handoff and verifies the descriptor stays open
through cancellation and closes only after the worker lease is dropped. The
non-test backend remains unavailable, so the loader cannot produce a trusted
observation, query quotas, or publish success. Source acquisition does not
establish storage filesystem identity, namespace/mount correspondence or
project attributes.

### Physical supervision

The Broker refuses cleanup requests for a process handle outside its current
exact owned-child set. New real unprivileged tests verify that a timeout kills
and reaps an owned child and that a newly constructed supervisor refuses an
unknown child while the original owner retains it. A same-PID/different-process
handle test also verifies identity-safe refusal. Existing adversarial tests cover
late spawn, timeout, cancellation, unresolved cleanup and retained ownership.
This remains ordinary child-process supervision only: memory is not
restart-durable, and no test proves completion of uninterruptible kernel work.

### Workspace decision and verification

The single recommendation is **B, isolated task staging**, recorded in
[the workspace architecture decision](phase-13f-a5-workspace-architecture-decision.md).
The user approved it for offline design only, not implementation or execution.
The approach preserves immutable snapshot provenance and avoids exposing a
mutable client-project mount, but requires an independently verified per-task
quota-controlled writable container rootfs/upper and complete Podman storage
accounting. If that cannot be qualified, the design returns for a new decision;
no weaker mount strategy is implied.

Newly executed final checks: native debug tests (56 unit, 1
production-unavailable integration, 8 compile-fail doctests), release build and
release production-boundary test, formatting and warnings-denied Clippy passed.
The final WAL/SHM-capable SQLite VFS suite passed 19 tests. Focused Python
process-deadline tests passed 20 tests; full Python discovery passed 751 tests
(4 skipped). Independent review found no significant inventory-loader issue; the
SQLite review confirmed the documented same-UID namespace/SHM race limitation,
which remains an explicit production blocker rather than being represented as
solved. Final `py_compile` and diff checks passed.

## Remaining separately approved categories

Only Category 1 has been authorized. The following boundaries remain distinct:

| Category | Exact scope still requiring explicit approval |
|---|---|
| 2 - VM preparation | Operator-selected hypervisor and exact VM UUID; pinned guest image/kernel/toolchain/snapshot; 4-vCPU/8-GiB-RAM planning default; bounded 16-GiB OS disk; exact newly attached 32-GiB scratch-device serial; destructive format/mount/quota/project/inheritance setup; guest-only identities, subordinate IDs, cgroup/seccomp/LSM/service configuration; pinned artifacts/media and no implicit downloads; independent host/hypervisor supervision; exact cleanup/revert and evidence manifest. No lab/host target. |
| 3 - Read-only kernel qualification | Exact prepared VM/boot/device/inventory manifest; only fixed descriptor-bound GETINFO(id=0), GETQUOTA(registered project IDs), and enumerated read-only identity/configuration reads; helper UID/capability allowlist, deadlines and outputs; no quota writes, filesystem formatting/mount setup, exhaustion or container execution. |
| 4 - Destructive enforcement | Exact C-qualified scratch project domains; bounded byte/inode/concurrent/existing-file writers, explicit quota/configuration mutations, drift/failure scenarios, independent evidence and VM snapshot restore. Scratch-only destruction; no host/OS/lab files. |
| 5 - Real runtime/VFS acceptance | Exact approved VM, kernel, one rootless runtime and pinned image; SQLite/VFS transactions, WAL/SHM/checkpoint/crash, source-identity handoff, all writable runtime domains, exact task-owned lifecycle/containment and bounded failure tests. Requires successful prerequisites and new approval; no runtime-wide cleanup, network dependency installs, model commands or 13F-B. |
| 6 - Production deployment | Future exact host, package/configuration/enablement operations, privileges, backup/rollback, external supervision, independent full-row A.5 review and separate enablement decision. No production target or command is currently selected or authorized. |

Category 2 cannot be approved against unresolved placeholders. Its manifest must
name the exact VM UUID, snapshot and guest boot, source-image digest, scratch
block serial, package/artifact digests, mount and filesystem parameters,
identities/capabilities, configuration changes, resource/output/deadline caps,
independent supervisor and recovery destination. The prepared filesystem must
demonstrate at least 15.75 GiB and 241,664 free inodes while preserving the
7.5-GiB entitlement ceiling, 8-GiB continuous reserve and 256-MiB allowance;
128 GiB remains the absolute future allocation ceiling. Nominal disk size is not
usable-capacity evidence. Preparation approval does not authorize Categories 3-6.

## Executed baseline (not final evidence)

- A.5.1c.2a Rust: ABI20 unit +1 header +13 compile-fail; native43 unit +1
  unavailable +5 compile-fail; fixture21; protocol0 standalone; release unavailable
  and header tests passed. All four crates built debug/release offline, fmt and
  Clippy with warnings denied passed.
- Python v1 compatibility52 passed in28.857s during c.2a.
- Coordinated-program baseline Broker255 passed in110.179s.
- Existing Starlette/httpx deprecation and asyncio slow-task diagnostics are not
  acceptance evidence or newly corrected issues. Final program results follow
  after implementation; earlier results must not be recounted as final results.

## Final newly executed offline evidence

| Check | Result |
|---|---|
| ABI units / compile-only C integration / compile-fail | 22 /1 /15 passed |
| Native units / unavailable integration / compile-fail | 56 /1 /8 passed |
| Fixture Rust | 21 passed; binary/docs0 tests |
| Shared protocol | 0 standalone; unchanged goldens covered by Python compatibility |
| Release native unavailable / ABI header | 1 /1 passed |
| All four crate debug/release builds, fmt, Clippy -Dwarnings | Passed, locked/offline; no Rust warnings |
| Focused external-storage/lifetime/safety Python suites | 115 passed in49.746s |
| SQLite descriptor-relative VFS compatibility suite | 19 passed; includes WAL/SHM, locking, checkpoints and process-crash recovery |
| Focused Broker process-deadline suite | 20 passed |
| Final full Python discovery (includes Broker and v1 compatibility) | 751 run:747 passed,4 skipped,173.682s |
| Python compilation | Modified Broker/test sources compiled |
| Source/manifests/features/dependency closure and release symbols | No real quota invoker/activation or native fixture dependency |
| Whitespace / source diagnostics | Passed; index unchanged |

Commands used existing installed tools and dependencies:

```sh
cargo test --locked --offline --manifest-path prototypes/<crate>/Cargo.toml
cargo build --locked --offline --manifest-path prototypes/<crate>/Cargo.toml
cargo build --locked --offline --release --manifest-path prototypes/<crate>/Cargo.toml
cargo fmt --manifest-path prototypes/<crate>/Cargo.toml --check
cargo clippy --locked --offline --all-targets --manifest-path prototypes/<crate>/Cargo.toml -- -D warnings
python -m unittest tests.test_broker_runtime_storage tests.test_broker_existing_file_quota tests.test_broker_authority_lifetimes tests.test_broker_safety_transitions
python -m unittest discover -s tests
git diff --check
```

`<crate>` means ABI, native, protocol and fixture packages, not a new workspace.
Release integration tests additionally used `cargo test --release --test
production_boundary` for native and `--test header_layout` for ABI, locked/offline.
No package/toolchain installation occurred. No actual quota query or Podman
command was executed. Optional container and Ollama integration tests remain
skipped, not acceptance passes.

Python emitted one existing Starlette/httpx deprecation and179 asyncio slow-task
diagnostics during full discovery. No ResourceWarning, RuntimeWarning, destroyed
task or unretrieved-exception messages. Expected injected error diagnostics in
negative tests are not unexplained runtime failures.

Focused independent review found no significant inventory-loader issue. The
SQLite review confirmed that descriptor-relative operations plus sequential
identity checks do not prevent malicious same-UID name replacement or SHM
truncation races. These remain explicit limitations; no review opinion substitutes
for the executed tests or missing live evidence.

New permanent tests cover raw/libc return conventions, malformed/failed output
and command-buffer mismatches, borrowed-FD lifetime restrictions, acquisition
binding/size/freshness/source replacement, namespace correspondence, all four VFS
file kinds across nine operations and replaced identities, confinement negatives,
sealed attestation freshness, exact-worker identity/exit/reap/cleanup, retained
leases after dropped requests/crash, sticky terminal outcomes and every runtime
lifecycle command retaining the launch refusal. Existing F1-F5/R1-R6/C1-1,
capacity thresholds, file inventory and containment tests were reused, not replaced.

All matrix rows with implemented offline validation are now OFFLINE_VERIFIED for
their stated semantics. Rows explicitly MODEL_ONLY remain models. Every live
acceptance row remains INTEGRATION_PENDING / PRODUCTION_BLOCKED.

### Option B bounded staging continuation

Offline implementation in `synai/broker/snapshots.py` consumes only the exact
snapshot returned by the existing authenticated Core retrieval interface. It
binds task, project, immutable snapshot ID/digest, lease generation and import
operation; validates the manifest; applies file/byte/path/depth/deadline/inode
and allocated-block limits; uses descriptor-relative creation and verification;
and publishes the workspace last. A failed or partial import remains
unpublished and quarantined. The immutable source copy and writable task copy
are separate. Current claims do not include a separate live project-generation
value; source freshness is bounded by the immutable snapshot identity and lease
generation, not asserted against mutable project state.

Collection in `synai/broker/app.py` requires completed durable task state,
recorded exact container ownership and verified termination. It rejects unsafe
tree entries and emits bounded changed-file content with preimage/postimage
digests, provenance and a manifest envelope; artifacts are persisted under the
task slot and are never applied to the original project. The result's
`artifact_manifest_sha256` is the digest of canonical changed-file entries for
Core compatibility; `envelope_sha256` separately binds the stored envelope.
The exact final result envelope is size-checked before artifact persistence.

The offline lifecycle model exercises fixed ordered fake-evidence transitions
and assurance loss only. It permanently reports production execution as
unauthorized; no production adapter consumes its fake evidence.

The focused independent security review found and prompted correction of two
collection defects before final verification: the changed-file digest had been
computed over the wrapper rather than the Core-validated change list, and the
result duplicated the complete artifact payload. The full artifact is now
persisted once; the Core result carries the bounded change list once. Review
also confirmed that incomplete staging and uncertain cleanup must retain
quarantine; failed snapshot retrieval and interrupted copy tests assert that
state.

New verification for this continuation: 117 Broker, filesystem and Core result
authority tests passed; full Python discovery ran 761 tests (757 passed, 4
skipped); the final focused staging/import/quarantine set ran 33 tests and
passed; modified Python files compiled with `py_compile`; `git diff --check`
passed. No repository Python formatter/linter is configured and `ruff` is not
installed. Python emitted the existing Starlette/httpx deprecation and asyncio
slow-task diagnostics. No Rust source changed, so no Rust suite was rerun in
this continuation; the installed absolute-path Cargo toolchain is available.
Podman 5.7.0 manual pages were inspected only. No Podman command, container,
quota syscall, mount, VM, privileged setup, production registry activation or
project application was performed.

The exact Podman `cp` behavior for a created-but-never-started container,
rootfs/overlay writable-domain accounting, and independent identity continuity
through start remain NO-GO. Fake adapters and offline tests do not satisfy those
acceptance gates. SQLite VFS same-UID replacement and SHM-truncation risks also
remain unresolved and the prototype remains disconnected from the registry.

### Current offline blocker closure and verification

Baseline for this continuation: HEAD
`901579cb6fc5710ff0e406209f77d854fe1bf37b`, clean worktree and index. The
earlier Option B changes were already in this HEAD; they were not rebuilt or
modified here.

Native handoff change: `inspect_configured` now passes the acquired candidate
through the existing sealed validation pipeline, checks source/policy
digest-generation-identity binding, and transfers the source descriptor into
the shared descriptor lease used by asynchronous query work. Cancellation or
request-owner drop no longer releases this authority while an owned worker
retains the lease. The unprivileged regression test confirms the fd survives
source unlink and cancellation, then closes when the worker lease is released.
This does not authenticate storage identity or enable the refusal-only native
backend.

The VFS defect was independently reviewed. No VFS source change can enforce
same-UID access separation: descriptor checks and OFD locks cannot stop
non-cooperating writes/truncation or make path check plus `unlinkat` atomic.
The smallest acceptable VFS-preserving target remains the pinned SQLite engine
and registered VFS inside an exclusive, independently protected registry owner,
with narrow domain IPC and all schema/transaction/replay/recovery operations
kept in that owner. This requires an actual OS identity/MAC boundary and a
complete Broker-facing registry interface; neither is installed or integrated.
No same-UID IPC mock was added because it cannot demonstrate that boundary.
Registry production integration remains NO-GO.

New checks: native Cargo tests 58 unit + 1 production-refusal integration + 8
compile-fail doctests passed in both debug and release; locked/offline Clippy
with `-D warnings` and `cargo fmt --check` passed. SQLite VFS `make test`
rebuilt with GCC `-Wall -Wextra -Werror` and passed all 19 CPython/SQLite tests.
No C/Python code was changed; native Rust and documentation were updated. No
Podman, quota syscall, mount, VM or privileged operation was run. Exact VM
prerequisites and separately approvable campaigns are below.

### Protected registry owner IPC and crash-surviving supervision (Class A)

Added after the offline blocker closure above. It does not rewrite that
history. It supersedes only its "no owner module/IPC added" status. Both
components are **not activated**: no Broker code path constructs them, and
production readiness and launch refusals are unchanged.

**Registry owner** ([`synai/broker/registry_owner.py`](../../synai/broker/registry_owner.py))

- **Ledger and process split.** `BrokerRegistry` stays the sole ledger, with
  unchanged schema, transactions, replay, seal and recovery. It runs inside an
  owner process.
- **Storage custody.** `storage_owner` separates state-directory and sidecar
  custody from the Broker's policy identity. The policy digest changes only
  when the two identities differ, so existing seals are unchanged.
- **Domain move.** The guarded incomplete-preparation transaction moved from
  `app.py` into the registry as the domain method
  `finish_incomplete_preparation`.
- **Peer identity before any I/O.** Peer credentials (`SO_PEERCRED`) are
  checked before any byte is exchanged. Both sides refuse a shared identity.
  The server also checks `storage_owner == (euid, egid)`.
- **Authentication and framing.**
  - Mutual HMAC-SHA256 nonce handshake, then directional sequenced MAC'd frames.
  - Strictly sequential request ids.
  - Limits: 256 KiB per frame, 8 MiB per request, 64 MiB per response.
- **No SQL surface.** Only an allow-list of typed domain operations exists.
  Every argument is validated, and any validator exception becomes
  `argument_invalid`.
- **Remote `fail`.** A remote `fail` can only revoke authority, and the first
  failure cause wins.
- **Fail-closed latching.**
  - Any unexpected owner exception latches and fails the registry.
  - So does any oversize or unencodable result of a non-read-only operation.
  - So does a persistently failing listener.
- **Client latching.** The client latches `registry_owner_outcome_uncertain`
  on any transport, MAC, id or decode failure and never reconnects. A fresh,
  separately accepted client is required.

**Supervisor** ([`synai/broker/supervision.py`](../../synai/broker/supervision.py))

- **Journal.** Hash-chained, fsynced, in a private `Directory`.
  - Exclusive per-instance lock, with in-process serialization.
  - Rollback, and a latch, after any failed append.
  - A torn tail is discarded; any other corruption fails closed.
- **Gated start.** `posix_spawn` starts a gated trampoline. The worker cannot
  `exec` until its PID, start ticks, boot ID, PID-namespace inode and
  generation are durable. A supervisor crash before the gate opens makes the
  worker exit 125 without running.
- **Exact process control.** Kill and reap go through the pidfd. A timeout is
  never success.
- **Release proof.** Release is recorded only after:
  - the direct child has exited;
  - a fresh open file description of the same lease inode **and** random token
    takes `LOCK_EX|LOCK_NB`.
- **Restart reconciliation.**
  - Adopts only an exactly matching live process.
  - Never signals an unknown lease holder.
  - Treats a missing, replaced or unprobeable lease as unresolved.
- **Blocking states.** Any state other than running or released blocks new
  spawns until fresh evidence resolves it.
- **Scope limit (open gate).** The proof covers the direct child plus
  descendants that keep the inherited lease descriptor. A descendant that
  closes inherited fds and calls `setsid()`, or a worker that unlocks its
  lease, escapes the proof. Complete containment requires delegated cgroup v2
  (`cgroup.kill`, `populated 0`), which is host/VM-gated. The supervisor must be
  its children's only reaper. The journal is not authenticated against a
  same-UID writer.

**Newly executed evidence.** Environment: Ubuntu 26.04, `.venv/bin/python`
3.14.4, `TMPDIR=/home/luser/synai`, Bubblewrap sandbox.

- `tests.test_broker_registry_owner`: **27/27** passed. This includes one
  real-kernel `SO_PEERCRED` same-UID rejection. Other tests inject peer
  credentials and patch `geteuid`.
- `tests.test_broker_supervision`: **21/21** passed, stable over three
  repeats. The pidfd, `waitid(P_PIDFD)`, flock and `/proc` start-ticks
  behaviour is real. It includes actual SIGKILLed-supervisor-process restart
  tests.
- Pyenv 3.12.11: both modules passed (37 tests, before the review additions).
- Broker regression groups: 279 + 54 + 3 + 7 passed.
- Grouped full discovery: **828 run, OK, 4 optional skips**.
- **Mutation checks.** Each of these, when removed, fails at least one test:
  - frame MAC check
  - `recovery_incomplete` guard
  - argument and recursion handling
  - read-only classification
  - first-failure rule
  - lease-held check
  - start-ticks check
  - gate check
  - journal rollback and latch
  - instance lock
  - probe-failure handling
  - non-running-state blocking
  - lock-free wait

**Review.** A separately invoked `SynAI Security Reviewer` found no
critical/high issues. It reported 4 medium and 6 low findings, plus 1 medium
and 3 low introduced by the first repairs. All fixable findings were repaired
and covered by tests. The remaining items are accepted, documented
limitations:
- descendant containment (needs cgroup);
- the Broker-supplied clock;
- same-UID journal/lock tampering;
- handshake denial of service by a same-UID process without the key;
- unbounded journal growth.

The reviewer is another invocation of the same model family. It ran no
commands, so this is **not** independent acceptance review.

**Still required.**
- Provisioned distinct non-login owner UID with protected socket, key and
  state custody.
- Pinned reviewed VFS loaded inside the owner (blocked by the C rebuild).
  *2026-11-28:* the explicit offline binding is implemented and exercised;
  see the next section. A current-source build still has to pass CI, and
  live/independent acceptance is still required.
- Proof that a hostile Broker or task cannot open, write or truncate the
  DB/WAL/SHM.
- Cgroup-contained workers, and reboot/power-loss recovery on the approved VM.
- Independent review.

Registry production integration and supervisor activation remain **NO-GO**.

### Pinned VFS inside the owner and native fault coverage (Class A)

Added on 2026-11-28 in local commit `d94bd60`, which builds on published
`1c87b0e`. Nothing here is activated or approved: the defaults
`connection_factory=None` and `pinned_vfs=None` keep the existing code path
unchanged. This section records offline evidence at the scope it was
demonstrated. It is not live acceptance.

**Owner over the pinned VFS.**
[`registry_vfs.py`](../../synai/broker/registry_vfs.py) provides
`PinnedVfsConfig` and `PinnedDirfdVfs`. The configuration requires an absolute
extension path, a lowercase SHA-256 digest, an exact SQLite version, and
identifier-only VFS and entry-point names. `bind()` is permitted only before
`initialize()` and only once. It proceeds in this order:

1. Read the extension with `O_NOFOLLOW`. It must be a regular file, not group-
   or world-writable, owned by root or the effective UID, and at most 16 MiB.
2. Hash the bytes that were read.
3. Copy them into a sealed `memfd` (write, grow, shrink and seal seals), check
   the seals and size, and re-hash the sealed copy.
4. Load that copy through `/proc/self/fd`.
5. Require an executable `/proc/self/maps` mapping of the memfd's device and
   inode.
6. Bind the registry directory descriptor as the VFS root.

The process-wide state accepts only the same build and the same root.

`connect()` rechecks the root's device and inode, validates the name, opens
with `vfs=dirfd_prototype`, and requires `PRAGMA database_list` to equal
`(0, 'main', name)`.

Every failure installs a refusing connection factory and returns
`registry_vfs_unavailable` (503). There is never a fallback to the default VFS.
A failure after native loading begins poisons the process until restart.
`RegistryOwnerServer(pinned_vfs=...)` refuses a registry that is not bound to
that binding, with `registry_owner_custody_mismatch`.

[`test_broker_registry_owner_vfs.py`](../../tests/test_broker_registry_owner_vfs.py)
contains 11 tests in two groups:

- **Child process (3 tests).** A spawned child binds a fresh registry, provisions
  it, and runs authorize/complete/transition/task_slot through the real owner
  framing, HMAC handshake and serialization. It then checks:
  - Every connection the owner opens shows the root-relative `broker.sqlite3`
    in `database_list` and refuses an absolute-path `ATTACH`. A default-VFS
    control behaves differently on both discriminators.
  - The executable mapping comes from the sealed memfd, not the source inode.
    Rewriting the source after binding leaves `quick_check` at `ok`.
  - There are no WAL/SHM/interrupted leftovers.
  - A same-process restart rebinds and verifies the sealed ledger.
  - A different root, a different entry point, a wrong-root `connect()` and
    path-traversal names are refused.
- **In-process fail-closed (8 tests).** Missing file, digest mismatch, version
  mismatch, group-writable file, symlink, an unloadable file with a matching
  digest (poisons the process), bind after initialization or a rebind, an
  owner given an unbound registry while the default constructor still works,
  sealing semantics, the maps predicate, and configuration validation.

**Native fault coverage.**
[`dirfd_vfs.c`](../../prototypes/sqlite-dirfd-vfs/dirfd_vfs.c) changed: a failed
`munmap` in `xShmUnmap` now keeps the region, latches `SQLITE_IOERR_SHMMAP`,
and is retried by later unmap/close calls instead of being reported as
released.

The test-only `dirfd_vfs_faults.so` links the unmodified VFS source with
`--wrap` libc shims ([`test_faults.c`](../../prototypes/sqlite-dirfd-vfs/test_faults.c)).
Its C probe and [SQL suite](../../prototypes/sqlite-dirfd-vfs/test_dirfd_vfs_faults.py)
cover these cases:

| Required case | Test | Assertion |
|---|---|---|
| SHM allocation (`fallocate` ENOSPC/EDQUOT) | probe 1; `test_shm_allocation_failure_on_open_is_reported_and_retryable`, `test_shm_growth_allocation_failure_rejects_transaction_and_retries` | `SQLITE_IOERR_SHMSIZE`, no pointer and no new mapping; existing region data intact; retry succeeds; transaction rejected and committed count unchanged; later growth past 32 KiB commits 4301 rows |
| Growth-lock unlock failure | probe 2; `test_growth_unlock_failure_latches_the_connection_until_close` | `SQLITE_IOERR_SHMLOCK` latched on later map and lock calls; the peer gets `SQLITE_BUSY` until the latched connection unmaps; committed data unchanged |
| Unlock plus `munmap` failure | probe 3 | Tentative mapping retained (counted in maps, including deleted files) and released by the next unmap |
| Repeated `munmap` failure | probe 4 | `SQLITE_IOERR_SHMMAP` on every attempt; no re-map; release after disarm; reopen succeeds |
| File `fsync`/`fdatasync`, directory fsync | probe 5; journal, directory and WAL commit tests | `SQLITE_IOERR_FSYNC` or `SQLITE_IOERR_DIR_FSYNC`; a failed directory sync stays owed until it succeeds; a delete reports `DIR_FSYNC` after unlinking; rollback-journal commits do not become visible; WAL keeps prior data (replay of the reported frame is allowed) |
| Database lock-release failure | probe 6 | `SQLITE_IOERR_UNLOCK` keeps exclusion until a full unlock |

The CI job `deterministic-native` now forces a build of the fault extension. It
runs both suites under `make test`, runs the GCC analyzer on `test_faults.c`,
runs both suites under ASan/UBSan, and runs the owner-VFS tests with
`SYNAI_REQUIRE_DIRFD_VFS=1` against the freshly built `dirfd_vfs.so`.

**Latest status: CI_VERIFIED, not activated.** GitHub Actions
[run 46099909816](https://github.com/bswiat1218/SynAI/actions/runs/46099909816),
on `6ffffa5c5e362602dc1faf8f827092b9e514aa3f`, forced a current-source
build: 20 VFS tests, 8 fault tests, 7 owner prerequisites and 11 pinned-VFS
owner tests passed; the VFS and fault suites also passed 20 and 8 tests under
ASan/UBSan. The GCC analyzer, Rust build/test and pinned-owner compatibility
steps succeeded. The native job did not run the 26 Python-to-Rust cases
skipped by the Python jobs. Authenticated logs and step conclusions were
checked; see the
[verification report](../development/phase-13-verification.md#latest-ci-reconciliation--run-46099909816-2026-11-28)
for exact job IDs and all 31 Python skips. This supersedes the earlier
`IMPLEMENTED_UNTESTED` CI status, not the local missing-header limitation or
the live identity, isolation, quota and recovery gates.

**Historical local status at `d94bd60`:** the local sandbox had no
`/usr/include`, so the changed C code and `test_faults.c` were not locally
compiled. CI run 46095600898 covered only `1c87b0e`; the later run above
supplies the current-source CI evidence.

**Newly executed locally**, against working-tree content identical to
`d94bd60`. Environment: Ubuntu 26.04, `.venv/bin/python` 3.14.4,
SQLite 3.46.1, `TMPDIR=/home/luser/synai`, `-B`, Bubblewrap.

- Owner-VFS module: 11 passed. The child used the retained October 14
  `dirfd_vfs.so` (SHA-256 `d7f4d4c9…22c5`), copied to a private 0500 file. It
  therefore verifies the Python binding and owner path, not the changed C code.
- Focused owner, owner-VFS, supervision and safety-transition modules:
  82 passed. This includes a rerun of the 23-test baseline.
- The fault suite locally: 8 skipped (no build). With
  `SYNAI_REQUIRE_DIRFD_VFS=1` it fails at class setup, as designed.
- Mutation check: loading the unsealed source instead of the memfd fails the
  child test.
- Grouped full discovery results are in the
  [verification report](../development/phase-13-verification.md).

**Review.** Two `SynAI Security Reviewer` rounds (read-only, same model family;
the reviewer ran no commands).

- Round 1 findings:
  - MEDIUM: the extension's bytes could be rewritten between hashing and
    `dlopen` by a same-UID writer.
  - LOW: `dlopen` could reuse an object already loaded under the same name.
  - LOW: the maps check missed mappings of deleted files.
  - LOW: a test name overclaimed what it checked.
- All four were repaired with the sealed memfd, the post-load mapping check,
  deleted-file matching and the rename.
- Round 2 found no new or remaining high-confidence issue. Two caveats remain:
  - The mapping check detects a reused object only after its init code has run.
    The result is still poisoned and refused.
  - Behaviour under `vm.memfd_noexec=1` is unconfirmed. It is an availability
    risk only: the binding still fails closed.

This is not independent acceptance review.

**Not established:**
- A distinct owner UID, or socket/key/state custody.
- Protection against a hostile same-UID process (ptrace, or direct
  DB/WAL/SHM mutation or truncation) — still HIGH.
- Memory safety of the native VFS beyond the bounded CI sanitizer tests
  (leak detection was disabled).
- Real `ENOSPC`/`EDQUOT`, SIGBUS or power-loss behaviour. All faults here are
  libc-wrapper injections.
- Campaign 6 evidence.

Registry production integration remains **NO-GO**.

## Storage invariants

Hard entitlements7.5GiB /221,184 inodes; continuous reserve8GiB /16,384 inodes;
operational allowance256MiB /4,096 inodes; initial available capacity15.75GiB /
241,664 inodes. Count each quota domain once and use remaining entitlement, not
hard caps added to free capacity. Candidate sizes24/32/64/128GiB; maximum128GiB.
Nothing here authorizes allocation, formatting, mounting or quota modification.

## Completion classification

- Offline implementation: authorized code, bounded contracts/models/tests/docs
  completed; real adapters/VFS/runtime and kernel evidence explicitly pending.
- Isolated-VM acceptance: separately approved live experiments and review.
- Fully accepted A.5: every required acceptance gate and independent review passes.

Only the first classification is reachable by this offline program. Production
Broker execution and Phase13F-B remain unavailable/out of scope.

## Acquisition and external-boundary specifications

The new [native candidates](../../prototypes/quota-inspector-native/src/contracts.rs)
and [ABI acquisition types](../../prototypes/quota-inspector-abi/src/acquisition.rs)
are deliberately untrusted. No matching values or successful Result authenticate
a source or construct native authority. Expected identities must eventually be
independently acquired; metadata supplied by the same caller is only a model.
No transport, VFS, mount handoff, process supervisor or confinement policy was
installed. The worker model is test-only and non-test native inspection unavailable.

Complete role acquisition must enumerate bounded existing files, not merely the
native four listed leaves. Reuse the existing Broker recursive inode/depth bound
and per-file FD verifier. Account DB/WAL/SHM/journal/seals/markers/config/logs,
runtime metadata and task artifacts; reject omitted/unknown entries, traversal
cycles, unsafe permissions/links/project domains, mounts and exhausted bounds.
Sequential pre/post observations do not establish an atomic filesystem snapshot.
Dedicated identity and protected namespace ancestry must prevent untrusted races.

Future VFS integration must preserve independently pinned identities at every
open/create/read/write/truncate/lock/sync/checkpoint/close boundary and bind both
file kind and operation. Verify a new sidecar before its first write; do not
reinterpret a vanished active sidecar as safe absence. Confirm checkpoint/close
and cleanup before retiring pins. Crash, failed fsync/quota, lock inconsistency,
replacement or interrupted sealing remain unresolved; retain the existing sole
registry ledger and historical evidence, never create a replacement or reseal
uncertain success. This document and candidate checks do not implement SQLite
locking/fsync semantics or qualify an actual VFS.

The future exact-worker supervisor must independently acquire PID/start ticks,
boot/PID-namespace and generation binding, preserve owned descriptor leases through
physical execution, and report Complete only after exact-instance completion/
reaping and safe cleanup. Signals and caller cancellation are not those facts.
No fresh request or restart may release unresolved leases, infer absent work from
missing history or accept a recycled PID. The fake model's observations are not
kernel completion proof. A real supervisor and durable recovery remain separate.

## Consolidated disposable-VM qualification package — NOT AUTHORIZED

### Prerequisites and target identity

Planning defaults (not authorization): operator-supplied isolated x86_64 Linux
guest; 4 vCPUs; 8 GiB RAM; a bounded 16 GiB OS disk; and a separately attached
32 GiB disposable scratch disk. The two disks total 48 GiB and remain below the
existing 128 GiB future-allocation ceiling. The scratch filesystem must
independently demonstrate at least 15.75 GiB usable/free and 241,664 free inodes
before workload setup, while preserving the 7.5 GiB/221,184-inode project
entitlement ceiling, continuous 8 GiB/16,384-inode reserve, and 256 MiB/4,096
inode operational allowance. Raw disk size is not usable-capacity evidence.

Still unselected: host and hypervisor, exact VM UUID, guest OS image and digest,
kernel/build, boot image, scratch device serial/UUID, filesystem image, package
and OCI image digests, guest UID/GID assignments, privilege/capability
requirements, confinement profile, and recovery destination. Do not select the
host workspace, production state or existing quota lab. No allocation is
authorized until the operator supplies those exact values and approves Campaign
1's named operations.

The immutable preflight manifest must bind the VM UUID, host/hypervisor identity,
guest image and kernel digests, boot ID, vCPU/RAM/disk sizes, scratch device
serial and device major/minor, filesystem UUID/mount ID, UID/GID map, package
and image digests, active LSM/seccomp configuration, exact operation plan,
external supervisor and disposal/revert procedure. The evidence bundle is
written outside the guest to an operator-selected protected destination and
hashed after every campaign. Network is disabled by default; no package/image
pull, build, dependency install, or fallback download is implicit.

A separately approved real read-only quota backend (with independently reviewed
minimal unsafe invocation if necessary), trusted inventory loader, exact-worker
supervisor, native VFS and runtime identity/storage observer must exist before
their corresponding experiments. Current offline contracts are not substitutes.
Do not remove production gates to perform tests; use the explicitly approved
isolated qualification harness and retain fail-closed Broker behavior.

### Staged campaigns and explicit boundaries

Each campaign is a separate approval. Approval of VM setup does not authorize
quota changes, Podman execution, database destruction, or later campaigns.

| Campaign | Prerequisites and permitted operations | Bounded tests and resource limits | Required evidence and GO / NO-GO |
|---|---|---|---|
| 1. Provision and confine guest | Operator names exact host/hypervisor/VM UUID, guest image digest, kernel/boot digest, OS/scratch disk identities and revert target. Provision only the isolated guest with 4 vCPU, 8 GiB RAM, 16 GiB OS disk and newly attached 32 GiB scratch disk. Explicitly list any guest-only UID/GID creation, subordinate IDs, package installation, filesystem formatting/mounting, seccomp/LSM/system configuration and image import; none is automatic. | One VM; fixed disks only; no network; pinned local media; no host mounts, shared folders, host sockets, GPU, secrets or production data. No workload container start in this campaign. | Signed target manifest; hypervisor-observed VM/device identities; guest boot/kernel/package digests; effective capabilities, UID maps, cgroups, seccomp/LSM and mounts; external stop/revert proof. NO-GO on any identity mismatch, unpinned media, host-shared writable path, missing external supervision, or actual scratch capacity below policy. |
| 2. Read-only quota and filesystem identity | Campaign 1 passed; approved storage mounted and inventory installed; separately reviewed x86_64 syscall ABI and minimum privilege. Allow only descriptor-bound `quotactl_fd()` GETINFO(id=0) and GETQUOTA for explicitly listed project IDs, plus enumerated read-only mount/namespace/UUID/device/project-attribute observations. | Inventory <=16 KiB, <=32 roles, <=4 listed existing files per role; one request at a time; <=500 ms native observation budget and <=16 KiB request/response. No quota mutation, enumeration, path fallback, mount setup, or workload. | Raw request/response, errno, validity masks, unit conversions, FD flags/type, FS UUID/device/mount/namespace/project ID/inheritance, inventory digest/generation and privilege trace. Unsupported ABI, missing or stale evidence, unexpected privilege, wrong identity, or incomplete roles = NO-GO. |
| 3. Quota enforcement and exhaustion | Campaign 2 accepted; exact scratch FS/device, project IDs, ceilings, reserve and revert snapshot are bound; explicit approval for quota enablement/configuration, project attributes, write denial, and disposable data destruction. | Scratch only. Test byte and inode exact-boundary/over-limit, sparse allocation (logical and allocated), existing-file charging, concurrent writers, directory/inode exhaustion, WAL/SHM/log/metadata and reserve pressure. Keep project entitlements <=7.5 GiB/221,184 inodes; reserve >=8 GiB/16,384; allowance 256 MiB/4,096; all aggregate future allocations <=128 GiB. Every writer has a fixed deadline, byte/inode cap and externally recorded PID/start identity; stop at first bound. | Before/after kernel quota, inode, block, free-capacity and project/inheritance evidence; observed denial errno/point; concurrent writer and FD identity traces; snapshot/revert evidence. Any bypass, reserve breach, unexplained accounting, wrong project/domain, unbounded writer, or irreproducible denial = NO-GO. |
| 4. Podman 5.7.0 created-copy and rootfs continuity | Campaigns 1-3 passed; exact Podman 5.7.0 package/source and storage config digests, rootless identity/subordinate map, pinned local image digest, no-network plan, observer and external supervisor approved. Explicitly authorize container create/copy/start/stop/remove in this isolated VM. | One-at-a-time disposable containers; fixed approved resource profile (1 CPU, 1 GiB RAM, 128 PIDs, 128 MiB task workspace, 300 s wall-clock, 1 MiB output); no network/capabilities/devices/host mounts. Test `podman cp` to a container proven to be created and never started, then independently inspect exact rootfs/workspace object and storage before start; prove object identity remains continuous into actual execution and export. Repeat copy/import, failed copy, interrupted create/start, mount/unmount and restart cases within fixed operation counts. | Podman source/docs trace, exact state transitions, full container ID, before/after FD/fstatfs/mountinfo/overlay upper/work identity, project quota attribution, rootfs content manifest and evidence linking the verified object to the object actually used after start. A successful `podman cp`, CLI status, label, pathname or pre-start `stat` alone is not evidence. If created-state copy is unsupported/ambiguous or continuity cannot be independently proved, stop NO-GO; retain launch refusal. |
| 5. Writable-domain accounting and rootless isolation | Campaign 4's created/copy/rootfs continuity accepted; complete storage observer and project-quota attribution implemented. | Enumerate every write domain: overlay upper/work, graph/run roots, image-copy scratch, tmpfs, `/tmp`, logs, database state, task/export staging and metadata. Verify rootless/non-root task UID, no added caps, no-new-privileges, seccomp/LSM, no network/host PID/IPC, no sockets or host/Core mounts. Exercise CPU/RAM/PID/time/output/storage ceiling and multi-task pressure. No unapproved dependency installs. | Kernel-observed writable mount table, device/mount/FS UUID/project IDs/inheritance and quota counters tied to exact allocation; cgroup and confinement state; full byte/inode accounting before/during/after; teardown/recovery evidence. Any writable unaccounted path, shared unattributed domain, limit bypass or weak identity = NO-GO. |
| 6. Registry VFS and WAL/SHM durability | Campaigns 1-3 passed; distinct non-login registry-owner identity and private ancestry independently verified; complete narrow owner-side Broker RPC preserves existing schema, transaction, replay, seal, checkpoint and recovery semantics; VFS memory-safety/concurrency review passed. Keep the same pinned CPython SQLite engine and registered dirfd VFS. | Disposable registry only. Exercise transaction/cursor/row/exception/rollback compatibility, WAL/SHM growth/locks/checkpoints, multiple connections, owner-only writes, denied Broker/task rename/write/truncate/unlink attempts, process crash and VM power-loss/restart recovery, partial fsync and storage exhaustion. A hostile same-UID mutation demonstration is limited to a separate disposable VFS fixture, never the registry; if Broker/task shares the owner UID, stop before database tests. | Owner/Broker UID and peer-credential evidence; proof DB/WAL/SHM cannot be opened for write/truncated by Broker/task; SQLite engine/VFS registration identity; callback, lock, fsync, checkpoint and crash/power-loss traces; ledger/schema digest and recovery review. Any shared write authority, callback uncertainty, corruption, lost commit boundary, missing sidecar evidence or response ambiguity = NO-GO; no registry integration. |
| 7. Physical worker supervision and restart recovery | Prior applicable campaigns passed; external hypervisor/host supervisor owns the guest; exact worker identity acquisition, bounded monitor, restart log and retained task/descriptor leases reviewed. | One exact worker/task at a time; strict deadline/output/queue cap; ordinary exits, cancellation, injected blocked work, supervisor crash/restart, late spawn, PID reuse, unresolved cleanup and container termination uncertainty. No broad process kill or runtime prune. External supervisor may stop/revert the exact VM if guest work cannot be confirmed. | PID + start ticks + boot/PID namespace/generation, exact cgroup/container IDs, wait/reap/cleanup observations, durable ledger before/after, held lease evidence and external VM stop/revert record. Signal sent, request cancelled, absent PID or mock completion is not completion. Unknown ownership/blocked work/partial cleanup retains quarantine and is NO-GO. |

### Campaign R — read-only qualification

Proposed operations: qualify approved filesystem FD kind/flags and immutable
inventory source; read exact project GETQUOTA/GETINFO only; inspect mount/namespace/
UUID/device/project correspondence and existing-file assignments; qualify masks,
units, errno, unsupported kernels and missing records. Record all inputs/output
hashes, target versions and descriptor/source identities independently.
Do not execute legacy queries, quota enumeration/mutation or device-path fallbacks.
No successful query alone passes enforcement.

Required privilege is **UNQUALIFIED** until the approved target-specific kernel/
filesystem permission checks establish the minimum. CAP_SYS_ADMIN is broad and
not a quota-only grant; no automatic grant is acceptable. Broker remains zero
effective capabilities, separate from any approved restricted helper identity.
Reviewed syscall allowlist, no-new-privileges, LSM/capability bounds, protected
inventory/socket and exact-process supervision must be specified before launch.
This package does not install seccomp/AppArmor/systemd policy.

Read-only syscall intention does not eliminate setup/mount/runtime side effects.
Campaign R does not authorize storage provisioning or Podman initialization.
Those operations need explicit inclusion in the independently approved environment
setup; captured reports are not permission to start runtime commands.

### Campaign D — separately approved destructive enforcement/runtime tests

Only on the exact disposable approved filesystem and owned test domains:
byte/inode hard exhaustion, sparse allocation, concurrent writers, existing-file
charging, WAL/SHM/log/metadata exhaustion, reserve pressure, overlay/image scratch/
tmpfs accounting, configuration/source replacement, assurance loss, exact-owned
container stop/kill/absence, blocked-worker cancellation/crash/reaping and recovery.
Quota enablement/configuration, formatting/mounting, image loading or container
execution must be listed as explicit setup/operations, not implied by Campaign R.

Data may be modified or destroyed in these domains. Never target the host workspace,
Core state/secrets or existing quota lab. A trusted external campaign supervisor
must bind every worker/container to exact recorded identity, impose bounded
time/output/queue budgets, confirm termination/reaping and preserve evidence.
Unknown identity or unresolved physical work means stop admission, quarantine,
retain ownership/evidence and operator recovery—not broad kill/delete or slot reuse.

### Stop/recovery, evidence and NO-GO

Stop for wrong/unknown VM/device/namespace/image, missing capabilities/confinement,
unsupported interface/masks, stale/inconsistent evidence, unexpectedly writable
authority ancestry, capacity/reserve failure, quota bypass, identity drift,
unconfirmed containment/reaping or failed durable evidence writes. Do not retry
privileged fallbacks or change policy ceilings to turn a failure into success.

Recovery must inspect exact owned processes/containers/files and historical registry,
confirm physical cleanup and preserve interrupted state before separate authority
can be re-established. If exact ownership cannot be proven, use operator-assisted
recovery; do not enumerate arbitrary runtime objects or manufacture fresh history.

Acceptance evidence includes pinned target/version/config/LSM/syscall details,
immutable inventory/acquisition bindings, exact FD/process/container identity,
empirical write-denial and reserve measurements, syscall/error/mask observations,
VFS callback/locking/fsync/crash traces, runtime effective storage/mounted-source
evidence, cleanup/reconciliation results and independent review. Any required
missing row is NO-GO. Actual-host deployment, Broker enablement and Phase13F-B
remain separate later approvals even if the isolated campaign succeeds.

### Exact next operator decision

To begin qualification, the operator must first choose and supply the exact
isolated VM target: host/hypervisor identity and VM UUID (or explicit authority
to create a new one), guest image/kernel/boot digests, scratch-disk serial,
capacity and disposal target, evidence destination, and host-side independent
supervisor. The operator must then explicitly approve **Campaign 1 only**,
enumerating guest creation, disk attachment, any guest package/media import,
filesystem formatting/mounting, guest-only identities and confinement changes.
Until those values and operations are recorded, no provisioning command is
authorized. Campaigns 2-7 require separate approvals after the preceding
campaign's evidence is independently reviewed; in particular Campaign 3
authorizes quota writes/destructive exhaustion, Campaign 4 authorizes rootless
Podman lifecycle execution, and Campaign 6 authorizes disposable registry
crash/power-loss tests. No campaign approval implies production Broker
readiness, Phase 13G application or Phase 13F-B.

### Exact next operator decision

To begin qualification, the operator must first choose and supply the exact
isolated VM target: host/hypervisor identity and VM UUID (or explicit authority
to create a new one), guest image/kernel/boot digests, scratch-disk serial,
capacity and disposal target, evidence destination, and host-side independent
supervisor. The operator must then explicitly approve **Campaign 1 only**,
enumerating guest creation, disk attachment, any guest package/media import,
filesystem formatting/mounting, guest-only identities and confinement changes.
Until those values and operations are recorded, no provisioning command is
authorized. Campaigns 2-7 require separate approvals after the preceding
campaign's evidence is independently reviewed; in particular Campaign 3
authorizes quota writes/destructive exhaustion, Campaign 4 authorizes rootless
Podman lifecycle execution, and Campaign 6 authorizes disposable registry
crash/power-loss tests. No campaign approval implies production Broker
readiness, Phase 13G application or Phase 13F-B.

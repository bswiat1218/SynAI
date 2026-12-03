# Hard-bounded snapshot intelligence worker

Implemented offline for Phase 13. This is a Core availability/resource-control
boundary, **not** the production Broker execution sandbox or proof of hostile
same-UID host isolation. Broker and production sandbox remain **NO-GO**.
Browser Chat stays tool-free; Agent Tasks and Phase 13F-B are not enabled.

> **Later status (2026-12-01).** The Phase 13F-B task runner now uses this
> worker for all snapshot intelligence, as this document required. That
> runner is verified offline only and is not constructed in an ordinary
> launch; no HTTP route exposes the worker. See
> [project status](../../overview/project-status.md).

## Architecture and blocking work

Use `SnapshotWorker(store).run(project_id, snapshot_id, manifest_digest, kind,
payload, cancellation=event)`. The returned version-1 envelope contains the
exact authority, operation kind and result. `WorkerError.code` is an explicit
failure; existing snapshot-authority failures use `DistributedError.code`.
There is no fallback to in-process indexing, stale snapshots or minimal context.

| Blocking operation | Execution location |
| --- | --- |
| Snapshot object reads, hashing, source-view materialization, journaled publication and view verification | Child, including all of `SnapshotSource` construction |
| `_SnapshotRepositoryIndex.__init__`, pinned root descriptor, `_capture`, UTF-8 decoding and `_count_syntax_tokens` | Child |
| `_parse_file`, `ast.parse`, visitor traversal, symbol/reference collection | Child |
| `RepositoryIndex.query`, result traversal/copying/serialization | Child |
| Context task parsing, discovery/prioritization, source reads, budgeting and expansion | Child |
| Request/response structural validation, authority metadata checks, worker lease records and process management | Parent |

The child reuses the existing manifest-verified read-only adapter and index.
Its root descriptor, device/inode checks, no-follow file reads, content hashes
and availability checks remain active. Exact manifest digest and live binding/
device authorization are checked before construction, through index availability
checks and before returning; the parent independently checks authority before
launch and after output. The existing snapshot/view journal, accounting,
retention, expiry and cleanup behavior is unchanged. Expiry or revocation during
work can cause failure; this interface grants no extra retention authority.

`SnapshotStore.open_source` remains a **trusted synchronous development/test
adapter only**. All future untrusted task indexing must enter through the
supervisor, including source materialization, not merely wrap `query()`.

## Version-1 ceilings and enforcement

| Control | Default / hard maximum | Mechanism |
| --- | --- | --- |
| Address space | 1 GiB | Equal soft/hard `RLIMIT_AS` |
| CPU consumption | 20 CPU seconds | Equal soft/hard `RLIMIT_CPU`; kernel termination |
| Worker wall time | 30 s, including startup and IPC | Parent monotonic deadline and pidfd SIGKILL |
| Startup | 5 s, also bounded by wall deadline | Parent ready-frame deadline |
| Termination/cancellation/shutdown reap wait | 2 s per cleanup attempt | Parent kill and bounded wait; unresolved is failure |
| Open descriptors | 64 | Equal soft/hard `RLIMIT_NOFILE`; only IPC and lease inherited |
| Process/thread creation and exec | Zero after bootstrap | Linux seccomp denies fork/vfork/clone/clone3/execve/execveat |
| Core dumps | 0 | `RLIMIT_CORE` |
| Request / serialized response | 256 KiB / 1 MiB | Structural allocation checks and framed-size checks |
| Concurrency | One per data root | In-instance single flight plus inherited flock lease |

Profiles may only lower these ceilings; integers, finite durations and minimum
viable values are validated. The worker accepts at most 500 files and 64 MiB
snapshot content, with existing 1 MiB/file and syntax budgets. Cooperative
budgets still provide truthful incomplete/truncated diagnostics; they do not
replace kernel limits. A context discovery deadline is a failure, not the
legacy timer's minimal task-only successful package.
There is deliberately no 1-MiB `RLIMIT_FSIZE`: the child must journal view
publication in the existing shared Core metadata database, which can already
exceed that size. Source files remain individually bounded by the manifest;
Core database/storage hard quotas are a separate deployment requirement.

The maximum-size ASCII fixture has 500 files totaling exactly 64 MiB. Recorded
local observations and test commands are in
[the verification report](../../history/verification/phase-13-verification.md). That fixture justifies a
practical starting profile, not guaranteed success for every pathological
64-MiB input. Deep syntax, long identifiers and token floods either preserve
explicit diagnostics or fail within the hard profile.

## Installed bootstrap and IPC

Only Python **3.12.x** is supported. The supervisor fixes the current installed
interpreter and distribution entry script and rechecks their file identities.
Normal wheel and declared editable installations are supported; no model/
browser selects an executable, entry file, environment, data root or host path.
The Core account and its installation group are trusted; installation files
must be owned by root/Core and not world-writable. This is not protected custody
against same-UID/group modification.

The predicate follows symlinks and checks the resolved interpreter. GitHub run
46192893406 refused the preinstalled setup-python interpreter
`/opt/hostedtoolcache/Python/3.12.16/x64` (ubuntu-26.04 image 20261122.9) at
the executable check. That image's build runs the toolcache installer before
`configure-system.sh` (`chmod -R 777 /opt`), so world-writability is the
expected failing condition. The observational `toolcache-trust-diagnostic` CI
job (it reports a refusal without failing) records the observed owner, group,
mode and per-condition result. CI runs the
Python suite from a venv created with the dpkg-owned Ubuntu 24.04
`/usr/bin/python3.12`, after a non-root preflight that applies the same
predicate. Do not relax the predicate for writable tool caches; use a trusted
interpreter instead.

Launch uses `-I -S -B`, `/` as working directory, a fixed locale-only environment,
no stdin/stdout/stderr inheritance and explicit descriptor inheritance. `-S`
prevents site startup and `.pth` execution before confinement. Standard-library
bootstrap applies limits, parent-death SIGKILL, no-new-privileges and seccomp
before adding the fixed installed package paths or importing the processing
stack. Missing controls fail closed. Parent checks the actual kernel rlimits,
seccomp mode, no-new-privileges, single thread and absence of startup children
before sending source authority. Supported syscall tables are Linux x86-64 and
aarch64; x32 numbers are killed. Aarch64 is not locally exercised.

Private socketpair framing is a four-byte network-order length followed by one
bounded UTF-8 JSON object. There is one ready frame, one request, one response
and EOF. Zero/oversized lengths, truncation, duplicate keys, nonfinite numbers,
deep structures, unexpected fields/messages, trailing bytes and wrong
provenance fail. The parent never reads more than the declared allowed frame.
No pickle, multiprocessing payloads, shell, tool dispatcher, project imports or
model-generated Python are used. Source Python is parsed, never executed.

Kinds are `verify`, `query`, `context` and `expand`. Queries preserve the ten
existing repository operations and their bounded `name`/`query` semantics.
Context accepts task, metadata, current step, prior relative path selections,
budget and result limit. Memory retrieval is outside this offline interface.
Expansion accepts an existing envelope and `ContextExpansionRequest` fields.
Only the exact latest successful context/expansion envelope issued by the
**same supervisor instance** is accepted. Its bounded digest is held in trusted
parent memory; relabeling, content tampering, older envelopes and restart reuse
fail. This is deliberately not a durable browser context capability.

Output validators enforce envelope identity, context serialization/accounting,
requested budget/reserve, query metadata and safe record locations. Kernel
`getrusage` observations report CPU seconds and peak RSS; these are diagnostic
observations, not independent host-qualification evidence.

## Ownership, termination and recovery

The parent durably records intent in a private bounded lease file, launches
behind the request gate, opens a pidfd and records PID/start ticks/boot ID/PID
namespace before dispatch. Only this supervisor reaps its direct child.
Timeout/cancellation sends SIGKILL to that exact pidfd and waits for reaping.
Successful results also require clean child exit, EOF and completed ownership
persistence. Cancellation/deadline is rechecked after final authority validation,
persistence and tentative envelope hashing before success is published.

Unlike the Broker's process-group/descendant-lease design, this fixed worker
does not run workloads that may spawn descendants. Seccomp prevents their
creation, including setsid/close-fds escape attempts that require first creating
a process. The startup child inventory is empty and the direct worker is reaped;
there are no permitted owned descendants to collect. Broker process authority,
journals, runtime and protected-filesystem assumptions are not imported.

An unresolved kill/reap retains the exact Popen/pidfd/lease in bounded
instance-owned quarantine (at most those two descriptors). It never reports
cleanup or shutdown complete, and later `close()` retries exact cleanup.
Normal exit paths close all descriptors. Releasing an uncertain ownership
handle merely to produce a clean result would be unsafe.
While custody of a worker process is retained, a call bound to the retained
task is refused with `worker_cleanup_unresolved`, and any other call is
refused with `worker_custody_held` before lease, intent or launch; before
admission that call fails as `context_worker_failed`, and an admitted task's
intelligence tool call receives a tool error.

If the parent dies before dispatch, gate EOF prevents source processing;
after confinement, Linux parent-death SIGKILL terminates the worker. The
inherited lease blocks another supervisor until the child releases it.
Restart never replays old work. A released lease with an absent/different
recorded process permits a new request; an exact process still present,
including an unreaped orphan zombie, or torn/unsafe state refuses admission.
External reaping belongs to the OS/service manager; no foreign PID is killed.
Interrupted view staging remains governed by the existing snapshot journal.

## Limits of this milestone

- Parent SQLite reads, lease fsync, trusted installation checks and filesystem
  cleanup are synchronous control-plane I/O, **not hard-time-bounded**.
  Deadline checks prevent late success, but cannot interrupt a blocked parent
  metadata/fsync syscall. The hard preemption guarantee covers child source
  reading, materialization, parsing/indexing, context generation and IPC.
- Uninterruptible kernel I/O may resist SIGKILL. This produces unresolved
  ownership, not successful cleanup; it needs operator/OS resolution.
- Same-UID hostile filesystem access, native parser exploitation, storage
  quotas, power-loss durability, swap/host reserves and full host isolation
  require separate deployment qualification. Seccomp here is a narrow
  process-creation/exec deny filter, not a general filesystem/network sandbox.
- Real sealed-source mutation was blocked by the command sandbox. Replacement
  tests use injected observations, not claimed live filesystem-race evidence.
- A fresh separate-context static review is recorded; reviewer model identity
  and separate-model independence were not verifiable.

Next: Phase 13F-B's separately authorized Core task/approval and Broker adapter
must use this worker for immutable snapshot context. Production sandbox
acceptance and the existing Broker **NO-GO** gates remain prerequisites.

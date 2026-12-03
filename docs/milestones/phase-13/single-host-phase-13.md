# Phase 13: single-host reassessment and completion path

> **Adopted completion path** for the single-host target, and the plan current work follows. On 2026-12-03 the owner adopted the single-host, single-operator, single-task path as the product development target ([ADR 0008 decision record](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03); engineering work in the [qualification plan](single-host-qualification.md)). [ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md) is the conditionally approved engineering direction; it is not security-accepted and not production-authorized. Execution remains unavailable and **NO-GO**. *(Superseded 2026-12-03: "**Proposed completion path** … Its status remains 'proposed target': no owner decision adopting it is recorded.")* It is a plan and an assessment, not an acceptance record, and it does not amend the [A.5 matrix](../../security/phase-13f-a5-acceptance.md). See also the [roadmap](../../overview/roadmap.md#two-phase-13-targets) and [project status](../../overview/project-status.md).

**Status: product development target adopted by the owner (2026-12-03);
not host qualified; execution remains unavailable and NO-GO.**
*(Superseded 2026-12-03: "Status: proposed target; execution remains
unavailable.")* This document
reassesses the existing architecture for the personal `home-server`
deployment. It does not amend the historical
[A.5 acceptance matrix](../../security/phase-13f-a5-acceptance.md), authorize
host changes, or establish that a sandbox works. The
[trust boundaries](../../architecture/trust-boundaries.md), existing readiness
refusals and explicit approvals continue to apply.

## What exists

| Component | Current state and the remaining gap |
| --- | --- |
| Core and web | Authenticated single-user Chat, project/device metadata and snapshot storage work. The Sandboxes page is informational. Since Phase 13F-E the Agent Tasks page is a supervised workbench backed by production-task routes, but with ordinary initialization no task controller exists, every mutation returns `503 production_broker_not_qualified` and the controls are disabled; see [Phase 13F-E](phase-13f-e-agent-tasks.md). Execution is explicitly unavailable. Chat has no tools. |
| Client Agent | Linux pairing, local binding, preview and per-upload consent exist. There is no patch receipt, preview, application or local write authority. |
| Planning and agent | `Planner`, `ModelRouter`, `VerificationEngine`, the repair classifier and `ReviewEngine` are reused by the offline Phase 13F-B `ProductionTaskRunner` (`synai/web/task_lifecycle.py`). Repository intelligence goes only through `SnapshotWorker`, and the plan goes through `SnapshotPlanningWorkspace`. The runner is a Core service API with no web route, Chat path or UI control. |
| Core–Broker | Offline Phase 13F-B implemented: durable SUPERVISED task/approval authority (`synai/web/task_authority.py`, schema v12), production claim hooks in `CoreBrokerAuthority`, and the `BrokerExecutionAdapter` (`synai/web/broker_adapter.py`). These are verified only against a deterministic Broker double. Phase 13F-C adds the offline Core→Broker mTLS transport (`synai/web/broker_transport.py`) and wires production authority into the Core control app; it is tested only offline over loopback with test PKI and is not wired to any route or UI. Phase 13F-D adds offline exact-allocation cleanup evidence, a signed Broker reconciliation exchange over the same mTLS boundary, and an authenticated operator reconciliation API that releases the slot only on verified exact removal. The operator routes are wired into the Core launcher through the Broker control composition. While Broker readiness is NO-GO they serve authenticated read-only inspection and audit-only `retain` decisions; every release is refused: no Broker transport is injected, fresh evidence is refused as unqualified, and removal needs a separate default-off authorization. There is no host cleanup evidence. See [Phase 13F-B](phase-13f-b-production-task-authority.md), [Phase 13F-C](phase-13f-c-broker-transport.md) and [Phase 13F-D](phase-13f-d-reconciliation.md). |
| Broker | A restricted service, staged snapshot handling, result validation, operation ledger and rootless Podman adapter exist. Readiness is deliberately refused and the identity-preserving workspace/runtime adapter is unfinished. No verified sandbox has been activated. |
| Host | This session saw hostname `home-server`, Podman and snap LXD/LXC executables, but the command sandbox hides `/run/user`, cgroup controllers and snap sockets. Version probes failed; the effective host runtime, service identities, LSM, images and storage are **not freshly verified**. Previous host observations are historical. |

`CodingAgentRuntime` and its verifier currently assume a local workspace,
backend/session identity and, for verification, the `terminal` tool. Broker
operations instead require separately signed claims and structured, restricted
arguments. A path or local checkpoint is not a distributed authorization.
The snapshot index retains manifest-verified bytes and pins its view. The
[supervised index/context worker](../../architecture/components/index-context-worker.md) now performs the
entire source materialization, capture, indexing and context operation in a
preemptible child with kernel limits. The synchronous adapter remains for
trusted tests/development only and is not an untrusted-task fallback.
Planner path validation still consults a filesystem view. The index is not a
production task authority or a substitute for a protected execution workspace.
Snapshot commits are journaled (`snapshot_commit_journal`, schema v10): the
reservation is committed to SQLite before staging exists, and each created
object's identity is recorded after creation but before any data is written.
Restart recovery removes only identity- and content-verified owned objects
(plus still-empty expected entries created just before a crash beneath a
staging root whose recorded identity matches); a staging root created before
its identity was recorded, or any other ambiguous object, is quarantined,
charged and kept.
Source-view staging has durable identity records, expiry coordination and
process-crash recovery. Admission charges logical content, conservatively
reserved allocation and inodes for uploads, commit staging, committed
snapshots (including retained expired ones), source views, view staging and
measured quarantined or unattributed data, and refuses admission when usage
is invalid, overflowing or unmeasurable. Unjournaled legacy orphans still
block new storage admission pending operator review. These are application
admission limits: Core storage is not a filesystem-enforced hard bound, and
crash recovery has not been validated against power loss or hostile same-UID
mutation.
The existing `SUPERVISED` mode requires a plan decision; `AGENT` and
`AUTONOMOUS` do not. For the requested explicit plan approval, F-B should
reuse the supervised plan gate rather than assume that either latter mode
already provides one. This is separate from Assisted mode for repository
development.

## Requirement classification

These categories are a product-scope assessment, not changes to active gates.
An alternative implementation must be reviewed and demonstrate the same
essential properties before its own gate can be accepted.

1. **Essential for safe operation.** A separate unprivileged Broker identity;
   rootless isolation and the existing enforcing LSM/seccomp/capability gates;
   an operator-approved digest-pinned image; no container-runtime authority
   for Core; no host or original-project bind mount; a validated exact
   snapshot; no network by default; CPU, memory, process, time, byte, inode
   and output limits; explicit plan and sensitive-operation approvals;
   Broker-side claims, current authority and replay/fencing checks; owned
   process/container termination and durable recovery; bounded, validated
   results; and separate local consent and preimage checks for patch
   application. A result is not successful while writers or cleanup are
   uncertain.
2. **Specific to the original strict A.5 target.** The ext4 project-quota
   inventory, native privileged inspector/ABI qualification, protected
   SQLite-VFS owner design, exact writable-layer accounting, isolated-VM
   campaigns and full independent A.5 deployment evidence remain mandatory
   for **that** existing implementation and its historical claims. A
   different bounded-storage design may make some particular mechanisms
   unnecessary, but cannot reuse their acceptance or bypass their checks.
   The LXD removal investigation is not a prerequisite to leaving LXD alone
   and pursuing a separately reviewed Podman design.
3. **Outside present scope.** Public-release/distribution work, multi-user
   and multi-tenant ACLs, horizontal scaling, other OS/CPU support, remote
   execution workers, and removing or migrating LXD merely for SynAI. Existing
   authentication, data compatibility and local consent still matter for one
   user.
4. **Future enhancements.** Multiple simultaneous tasks, network-enabled
   workloads, broader language/image matrices, automatic image updates,
   distributed fleets, richer autonomous policies and automatic memory
   migration. None is needed for the first single-task flow.

## Recommended runtime path

**Investigate rootless Podman behind the existing Broker first.** It reuses the
most implementation, fixed operation protocol and recovery machinery; LXD
would introduce a different daemon/API and new trust and lifecycle work.
Neither current LXD state nor a working Podman sandbox was established in this
session. Do not remove LXD. The legacy local `Sandbox` is not a substitute:
it can bind a host workspace and use bridge networking.

The smallest candidate to investigate is a **single task container with a
bounded tmpfs workspace**, not a host-project bind mount. Keep the existing
Broker's fixed image, non-root user, read-only root, no network,
`--cap-drop=ALL`, no-new-privileges, seccomp, LSM and `--log-driver=none`.
Import only the validated immutable snapshot; use a fixed, image-pinned
import/export mechanism, not a model-selected host path or shell. Collect
only bounded, validated changed files after proving that every untrusted
writer has stopped. A tmpfs may disappear when the container stops: the
design must prove a safe quiesce-and-export sequence while the workspace
still exists; otherwise mark the result interrupted/uncertain and do not
apply it. Restart does not imply replay or preservation of volatile work.

Candidate limits should start no larger than the existing `python-small`
profile: **1 CPU, 1 GiB memory, 128 PIDs, 128 MiB workspace, 300 s per
operation and 1 MiB output**, with at most one active task. A tmpfs workspace
also needs an independently enforced inode ceiling, initially at most
**4,096**, and the existing `/tmp` limit is **64 MiB / 4,096 inodes**.
Confirm effective memory **and swap** accounting, including both tmpfs
mounts. Snapshot inputs remain at most 500 files, 1 MiB per file and 64 MiB
total; current Core result envelopes are capped at 8 MiB. Any lower tested
limit must be reported rather than silently truncating. These are candidate
ceilings, not measured host enforcement.

Tmpfs bounds alone do **not** bound Podman graph/run storage, image scratch,
logs, Broker state, staging, exports or Core data. Identify and bound every
writable domain, reserve capacity, and demonstrate exhaustion and cleanup;
preload an approved image only after authorization. Avoid adding a native
inspector if an independently demonstrated existing mechanism suffices, but
do not infer a storage bound from a configuration value. Same-UID registry
mutation and process identity are still relevant; ordinary SQLite or labels
alone do not establish protected ownership.

### Concrete blocker

The current implementation cannot safely switch to this candidate by
configuration. `RootlessPodmanRuntime.verify_startup` unconditionally sets
`runtime_storage_accepted` false; `create_task` refuses
`bind_source_resolution_unaccepted`; and `BrokerService` separately latches
unaccepted filesystem, runtime-storage and SQLite/VFS boundaries. The
current file operations and artifact collector address a host-side workspace,
not an in-container tmpfs. The protected registry owner and crash-surviving
supervisor are offline components, not deployed authorities. A tmpfs path
therefore needs a reviewed import/export, storage, registry and process-
ownership design plus new evidence; no existing refusal should be removed or
treated as passed. If those properties cannot be established with the
existing runtime, stop rather than fall back to host execution or LXD.

## Dependency-ordered implementation

1. **Freeze the narrow design and inspect the host.** Capture host/runtime,
   identity, cgroup, LSM, image and storage facts without modifying the host.
   Specify the tmpfs lifecycle, complete writable-storage inventory, trusted
   process boundary, exact recovery behavior and a safe alternative if a
   prerequisite is absent. Include Core snapshot objects, source views,
   staging and retained active snapshots in the writable-storage inventory.
   Independently review it against the trust invariants; do not activate it
   from a test fixture.
2. **Broker isolation and recovery.** Implement the chosen task-scoped
   workspace import, controlled container lifecycle, validated export and
   complete resource/storage observation. Reuse snapshot validation,
   `BrokerRegistry`, owner/supervisor components where applicable, operation
   limits and exact-owned-object checks. Keep readiness unavailable until all
   essential evidence below exists. Test fake runtime, failure injection and
   crash boundaries first; then use an explicitly authorized disposable
   host environment for actual runtime acceptance.
3. **Phase 13F-B authority and adapter.** *Offline foundation implemented and
   repository CI-verified (`8092e01`, run 46208511690). The evidence is
   fake-Broker only. The offline mTLS transport (13F-C) and exact-allocation
   cleanup reconciliation (13F-D) are implemented and deterministically tested.
   Real-host handshake, real cleanup proof and host acceptance are
   outstanding; see the
   [first-task prerequisites](phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites).*
   Add a production Core task
   lifecycle and durable approval record bound to project, device/binding,
   exact snapshot/digest, plan/digest, policy, selected model/route, image,
   profile, expiry and operation scope. Connect the existing claim/lease
   ledger and mTLS control plane to real authorization, never the test token.
   Adapt `ExecutionBackend`/`Tools` to Broker operations without granting
   Core a runtime socket. Address local `Path`, session/backend identity,
   planner filesystem path validation, `preview`/preimage and verifier
   `terminal` assumptions explicitly. Before exposing snapshot indexing to
   untrusted task inputs, use the implemented `SnapshotWorker` interface for
   **all** source materialization, verification, index construction, queries
   and context/expansion. Its fixed Python 3.12 child has hard CPU, address-space,
   descriptor, process-creation, IPC and parent-enforced time bounds. Do not
   substitute the synchronous adapter: token budgets and cooperative checks
   cannot interrupt `ast.parse`, tokenizer operations or filesystem reads.
   Bind worker outputs to the exact snapshot; expansion envelopes are scoped
   to the issuing supervisor instance and are not durable task capabilities.
   Parent control-plane metadata/fsync I/O and hostile same-UID host isolation
   are not qualified by this milestone. Snapshot commit journaling and application-level
   byte/inode accounting are implemented offline; still verify physical
   storage limits (dedicated volume or quota) and power-loss recovery on the
   authorized host without touching unknown files, and resolve retained
   ambiguous legacy objects by operator review. Translate
   only approved structured arguments, with no host-shell fallback.
   Recheck live authority at each consequential operation.
4. **Agent orchestration.** *Offline runner implemented against the Broker
   double; first real disposable run blocked on steps 1–2.* From an explicitly captured snapshot build bounded
   context; route a model, produce and validate a plan, persist its provenance
   and wait for an explicit plan decision. Reuse the supervised approval
   gate, policy, checkpoints and task memory without treating historic
   path-bound memory as a logical-project identity. After approval, run
   scoped steps only through the accepted Broker. Run the existing verifier,
   at most **two** repair attempts for eligible code failures, mandatory
   reverification and the existing bounded review. Unsupported or unavailable
   checks must be reported as such, never as passed.
5. **Task UI and results.** *Offline API and workbench implemented in
   [Phase 13F-E](phase-13f-e-agent-tasks.md); not offline accepted, and refused
   by default.* Add an Agent Task workflow, separate from Chat,
   showing snapshot, model/plan, approval, progress, verification, repair,
   review, bounded diff and terminal/uncertain outcomes. Creation and
   approval require authenticated, CSRF-protected requests; availability
   remains false until the actual Broker gate passes. Reconnect refreshes
   durable state, not duplicate execution.
6. **Client patch application.** Define a versioned artifact/receipt bound
   to task, claim, snapshot, manifest, paths and pre/postimage digests. The
   Client Agent verifies its binding, previews exact changes, revalidates
   paths/preimages, requires fresh local consent and applies only within that
   binding using no-follow operations. Handle partial failure explicitly;
   persist per-file outcomes and never silently replay or force conflicts.
   Browser login, snapshot upload and plan approval do not authorize a write.
7. **End-to-end qualification.** Run the complete flow with an approved,
   disposable project and the accepted host sandbox; verify the table below,
   then document the exact commit, image, host identity, configuration,
   evidence and review. Until then the Agent Task UI remains disabled.

## Single-host acceptance tests

These are proposed checks for this narrower product target, **not** another
A.5 matrix. Each needs deterministic automated coverage and, where specified,
independent observation on the actual host. Record exact commands, versions,
fixture paths, resource readings, outcomes, skips and cleanup; an approved
test environment must not contain valuable project or application data.

| Scenario | Measurable pass condition |
| --- | --- |
| Complete task | One approved request against a named immutable snapshot generates a validated plan; executes in the accepted container; passes its declared checks; completes review; returns a provenance-bound diff. Verify the actual modified disposable copy, not just a success message. |
| Plan/operation denial | Missing, denied, expired, changed or replayed plan/operation approval produces **zero** Broker execution side effects. Tampered snapshot/digest, cross-task claim, stale lease and unsupported argv/mount/image are refused. Chat never invokes a tool. |
| Isolation | Inspect the live runtime: no host project, Core state, runtime socket or foreign allocation is mounted/reachable; network is unavailable; image root is read-only; non-root/capability/seccomp/LSM controls are effective. Attempts to read/write protected sentinel files fail and their pre/post SHA-256 values match. |
| Limits | In the approved disposable environment observe effective cgroup CPU ≤1 CPU, memory ≤1 GiB, PIDs ≤128 and the selected bounded swap policy. Exercise CPU, memory, fork, workspace byte/inode and `/tmp` byte/inode pressure; the requested maximum is never exceeded, failure is explicit, host/Core reserves remain intact and cleanup is verified. Record graph/run/log/staging bounds as well as tmpfs. |
| Time/output | A separately configured shorter test deadline expires; response is timeout/uncertain until every owned descendant is verified stopped. An output flood stays within 1 MiB and reports truncation, not success. Normal operation never exceeds the 300 s ceiling. |
| Cancel and death | Cancel during approval, import, execution and export; cancel twice; kill the owned worker/Broker at each durable boundary. No new step starts after revocation, no unrelated process/container is signalled, and no uncertain result is marked complete. |
| Restart | Restart Core and Broker after dispatch and while cleanup is pending. Reconcile only the recorded exact allocation; no ambiguous operation is re-executed, no competing writer is admitted and uncertain state survives restart. Prove stopped/absent before reuse; otherwise quarantine. |
| Snapshot storage | Under an explicit storage ceiling, account for active retained objects, view copies and staging, including byte/inode usage. Race expiry against view publication and crash during staging; after restart, every owned byte is charged, safely reclaimed or quarantined, with no stale expired view or deletion of unknown data. |
| Repair/review | A reproducible test failure triggers at most two scoped repair attempts and a fresh verification; an infrastructure error, timeout, denied approval or exhausted budget cannot be reported repaired. Review includes current validated evidence and cannot mutate source. |
| Patch | No local consent means zero project writes. A changed preimage, symlink, traversal, replay, revoked binding or unverified artifact is refused; a successful explicitly approved patch changes only declared paths and records before/after hashes. Any partial failure is visible. |
| Cleanup | After success, denial, timeout, cancellation and crash, verify exact-owned processes and containers are stopped/absent and task temporary storage is reclaimed or explicitly quarantined. Original source and application-state sentinel hashes remain unchanged throughout. |

## Operator actions and authorization order

> **Update, 2026-12-03.** The engineering packages, the retained read-only
> inventory script (`scripts/single_host_inventory.sh`), qualification
> campaigns 1–8 and the open operator decisions are now in the
> [single-host qualification plan](single-host-qualification.md), with the
> runtime design in
> [ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md),
> which the owner approved on 2026-12-03 as a conditional engineering
> direction ([decision record](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03));
> it is not security-accepted and not production-authorized. *(Superseded
> 2026-12-03: "with the proposed runtime design in ADR 0008 (not
> accepted)".)* For the inventory, prefer the script over the command list
> below, which is kept as written; the script defers `podman --version`.

No host mutation is currently selected or approved. First, an operator may
collect the following **read-only** observations in an ordinary host terminal
outside this command sandbox; no rollback is needed. Retain sensitive raw
output privately rather than committing it:

```sh
hostname
uname -sr
id
cat /proc/self/cgroup
cat /sys/fs/cgroup/cgroup.controllers
findmnt -T "$HOME" -o TARGET,SOURCE,FSTYPE,OPTIONS
if test -r /sys/kernel/security/lsm; then cat /sys/kernel/security/lsm; else echo "LSM list unavailable" >&2; fi
if command -v podman; then podman --version; else echo "Podman unavailable" >&2; fi
```

For deeper Podman inspection the exact command is `podman info --format
json`. It may initialize user runtime/storage directories on a first use, so
do not run it without approval of that possible write. Risk: creation of
runtime/graph metadata; rollback, if needed, is to stop the probe and remove
only newly created, verified-unused objects after inspecting the pre/post
inventory, never `podman system reset` or shared storage. This command does
not run a container and is not isolation acceptance.

After the design review, determine whether a distinct Broker identity,
subordinate IDs, an image, storage bounds, LSM configuration or a
disposable test allocation actually need provisioning. Each mutation or
container test requires a single explicit approval naming the host, identity,
paths/image digest, exact command, bounds and rollback. Those commands cannot
yet be specified safely: the sandbox hides the necessary existing host state,
and inventing account names, paths or cleanup targets could damage an
installation. The approval manifest must include a pre-change inventory and
rollback limited to newly created, verified-owned resources. No LXD removal,
quota change, host-security change, service installation or production launch
is implied.

**Current decision:** ordinary offline development is **GO**; the actual
sandbox and full Agent Task flow are **NO-GO** pending implementation,
independent review, exact host authorization and live evidence. The offline
Phase 13F-B authority, adapter and runner do not change this: production
execution stays disabled until the Broker host is qualified.

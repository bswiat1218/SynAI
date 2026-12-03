# ADR 0008: Single-host tmpfs task workspace

- **Status:** **Owner-approved engineering direction (conditional on
  feasibility, mandatory conditions 1–14, independent security review and
  host qualification). Not security-accepted. Not production-authorized.**
  The [Option B workspace decision](../../security/phase-13f-a5-workspace-architecture-decision.md)
  and the [A.5 matrix](../../security/phase-13f-a5-acceptance.md) remain in
  force for the existing Broker and the strict A.5 target, and every
  readiness refusal stays.
  - *Superseded status (2026-12-03, before the owner decision):* "Proposed —
    owner decision required; not accepted. No owner decision is recorded."
- **Date proposed:** 2026-12-03. **Owner decision recorded:** 2026-12-03; see
  the [decision record](#decision-record-2026-12-03).
- **Review so far:** at `8aa8e1d`, an Architect recommendation and a Security
  Auditor **AGREE WITH CONDITIONS**. At `d510af6`, an Architect design report
  and a Security Auditor review, with the verdict "acceptable as
  implementation basis with required changes" (0 Critical, 0 High); its
  corrections are integrated in the conditions below. All of these are
  static reviews by agents that report as "Claude by Anthropic" (version not
  verifiable). They are **not** an independent review. Round 2 re-review
  found no Medium-or-higher issue; the round-3 edits (ADR conditions 3, 4,
  6, 9, 12 and the Package 0 design of record) and the 2026-12-03
  post-commit wording fix to exec admission have not been re-reviewed. See
  the verification
  record entries for
  [`d510af6`](../../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03)
  and
  [`8aa8e1d`](../../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03).
- **Scope:** the [single-host path](../../milestones/phase-13/single-host-phase-13.md),
  adopted by the owner on 2026-12-03 as the product development target (not
  host qualified). Engineering work is in the
  [single-host qualification plan](../../milestones/phase-13/single-host-qualification.md).

## Context

The Broker cannot hand a workspace to a container with accepted identity
continuity. The existing runtime adapter refuses every Podman invocation and,
innermost, `bind_source_resolution_unaccepted`
(see the [concrete blocker](../../milestones/phase-13/single-host-phase-13.md#concrete-blocker)).
Option B quota staging, recorded in the workspace decision, still has open
NO-GO questions: created-state `podman cp`, pre-start rootfs identity
continuity, and overlay upper/work quota attribution. If any answer is
unavailable, that decision document says to "request a new decision rather
than implementing a weaker path"
(`docs/security/phase-13f-a5-workspace-architecture-decision.md:333`).

Latent defects exist in the currently refused create policy
(`create_arguments`, `synai/broker/runtime.py:260-283`): `--userns keep-id:uid=65532` with
`--user 65532` runs task code as the Broker host UID (High, latent); no
`--memory-swap`; `--ipc private` gives an unbounded `/dev/shm` and
`/dev/mqueue`; the `sleep infinity` init runs as the task UID; the ordinary
`submit` path is unpinned. They are not reachable today because the path is
refused.

## Decision record (2026-12-03)

The owner's decisions, in the owner's words:

> "The single-host, single-operator, single-task completion path is adopted
> as the product development target."

> "ADR 0008's bounded tmpfs workspace is approved as the engineering
> direction, conditional on feasibility, completion of its mandatory
> conditions, independent security review and host qualification. This is
> not final ADR security acceptance or production authorization."

> "Prefer a dedicated fixed-size filesystem for bounding Broker-side storage
> if the inventory and reviewed design establish that it satisfies the
> necessary isolation, capacity, inode and accounting requirements. Do not
> provision it yet."

Deferred by the owner: Podman runtime probes, host modifications, LXD
operations and unrelated repository maintenance.

| Level | State |
| --- | --- |
| Product direction | **Adopted**: the single-host path |
| Engineering design | **Selected, conditionally**: this ADR, subject to the conditions below |
| Security properties | **Not accepted**: no independent security review and no host qualification exist |

## Decision

Owner-approved engineering direction, conditional. One rootless container per
task, with a bounded tmpfs workspace:

- `--tmpfs /workspace:size=128m,nr_inodes=4096`; no host-project bind mount;
  `--network none`.
- Import and export go only through a fixed in-image helper,
  `synai-workspace`, using length-prefixed frames on stdin/stdout over
  `podman exec -i`. No `podman cp`.
- New container lifecycle states, including `IMPORT_VERIFIED`, `QUIESCING`,
  `QUIESCED` and `EXPORTED` (condition 12).
- On restart: contain and mark interrupted; never resume.
- A new unconditional refusal, `tmpfs_workspace_acceptance_pending`, is added
  and remains until this design is accepted and qualified.

Candidate limits, proposed and **not** measured host enforcement: 1 CPU,
1 GiB memory, swap 0, 128 PIDs; workspace 128 MiB / 4,096 inodes; `/tmp`
64 MiB / 4,096 inodes; 300 s per operation; 1 MiB output. tmpfs pages are
charged to the memory cgroup, so effective workload memory is about 800 MiB
(Assumption).

**Feasibility is conditional.** The quiescence and export sequence is
feasible only if host evidence shows all of the following: rootless
`--uidmap` semantics as assumed; the cgroup v2 freezer delivering SIGKILL to
frozen tasks; zombies not visible in `cgroup.procs`; cgroupfs read-only
inside the container; and the required pidfd `setns` behaviour and
capabilities. If any of these fails, the refusal stays.

## Mandatory conditions

Revised 2026-12-03 from the `d510af6` design report, with the Security
Auditor's corrections integrated. All must hold before this ADR can be
security-accepted or the path qualified. The detailed protocol, test lists
and file scopes are in the
[Package 0 design of record](../../milestones/phase-13/single-host-qualification.md#package-0-implementation-ready-scope-design-of-record)
and the
[storage recommendation](../../milestones/phase-13/single-host-qualification.md#storage-recommendation).
The original ten conditions are kept, marked superseded, under
[original conditions](#original-conditions-superseded-2026-12-03).

1. **Decision scope.** The 2026-12-03 owner decision approves an engineering
   direction only. Security acceptance requires conditions 2–14 to be
   evidenced, an independent security review, and campaigns 3 and 4 to pass.
   Option B stays in force for the strict A.5 target.
2. **Identity mapping by exclusion.** `--uidmap 0:1:65534 --gidmap 0:1:65534`;
   no `--userns`, `keep-id`, `--group-add` or `keep-groups`. The Broker UID
   is absent from the container user namespace (option (a)); "mapped but
   unusable" (option (b)) is rejected. The Broker account has exactly one
   subordinate range of 65,536 that overlaps no other subordinate range,
   account ID or LXD's effective idmap. Host `/proc/<init>/uid_map` and
   `gid_map` are exactly `0 S 65534`. A readiness check and campaign 4
   evidence show `kernel.overflowuid` and `kernel.overflowgid` equal 65534.
3. **Fixed roles.** init 65530 (a fixed in-image reaper that never forks or
   execs); helper 65531 (the import readback of condition 6, then
   task-result export only after `QUIESCED`); task 65532 (import before any
   untrusted code, then task execs). Workspace root
   `uid=65532,gid=65531,mode=2750`. Every exec sets `--user` and `--workdir`.
   From the host, every process shows identical role-table Uid and Gid
   values, empty `Groups`, all capability sets 0, `NoNewPrivs 1` and
   `Seccomp 2`; no process has container UID 0. The seccomp profile
   *content* is pinned, not only its hash, and whether `CLONE_NEWUSER` and
   io_uring are denied is decided and tested.
4. **Exec exclusion and write-ahead revocation.** `QUIESCING` is committed
   before any freeze or signal. Untrusted task execs (`execute` operations,
   `--user 65532`) are admitted only from `running`. The only trusted execs,
   each in a single state, are: (a) the 65532 import exec of
   `synai-workspace import`, only in `started`, before any untrusted exec;
   (b) the 65531 import readback, only in `started`, after (a) has exited
   and before `import_verified`; (c) the 65531 task-result export, only in
   `quiesced`. Every other exec in any other state is refused. The in-band
   exclusion is the existing operation-custody rule
   (`_require_operation_custody`, `synai/broker/registry.py:1098-1108`),
   which exempts `cancel` and `terminate`; those two are refused with
   `worker_custody_unresolved` while another operation is unresolved
   (`task_has_other_unresolved_operations`, `synai/broker/app.py:1704-1711`).
   Quiescence runs inside `complete`, so no concurrent operation is in
   flight, and a `cancel` or `terminate` arriving during `QUIESCING`,
   `QUIESCED` or `EXPORTED` is refused; any later one leads only to
   containment and quarantine, never to resumed execution. Before the
   freeze, a drain proof is required: `ChildProcesses` has no unresolved
   process; a version-pinned `podman inspect` shows no exec
   sessions; and a host scan finds no `conmon` or `crun exec` for the
   container ID. Containers are created with `--no-healthcheck` and
   `--restart=no`, and inspect rejects any `Config.Healthcheck`. Only the
   Broker can exec: no Podman API socket, a non-login Broker account, and no
   runtime authority for Core.
5. **Host-side quiescence.** `cgroup.freeze = 1`, confirmed through
   `cgroup.events`. Every node of the subtree is enumerated (an unexpected
   child cgroup quarantines), cross-checked against a pid-namespace
   enumeration, with host evidence of the cgroup directory owner. After
   `pidfd_open` and before SIGKILL, the target's `/proc/<pid>/cgroup` must be
   inside the pinned subtree, identified by the cgroup inode recorded at
   `STARTED`, and its pid-namespace ancestry must match the container's.
   Every read is bracketed by a pidfd liveness check. On a mismatch, nothing
   is signalled and the container is quarantined; a failed `/proc` read also
   quarantines and is never skipped. Within at most three rounds, while still
   frozen, the process set must equal {init}. `QUIESCED` is persisted with
   the evidence before the thaw. Optional hardening: before the thaw, lower
   `pids.max` to exactly what the helper needs and watch `pids.events`.
6. **Trusted export.** The only export permitted before `QUIESCED` is the
   import readback that gates `IMPORT_VERIFIED`: it runs as helper 65531
   through `podman exec --user 65531:65531`, after the 65532 import exec has
   exited and before any untrusted exec, while the host process set is
   {init} plus at most one 65531 process (otherwise quarantine). Task-result
   export happens only after `QUIESCED`: thaw, then
   `podman exec --user 65531`. The checkpoints at READY, at END and after
   exit are **detection only, not proof**: any 65532 or unknown UID kills the
   helper, quarantines and discards the artifact. The container is not
   stopped before `EXPORTED`; losing init means interrupted. This replaces
   the earlier "`populated` check" and "verified before, during and after
   export" wording. Option B2, exporting with the cgroup still frozen through
   a `setns` child, is the recorded stronger fallback.
7. **Mount set.** Exactly: the read-only rootfs; `/workspace` and `/tmp`
   tmpfs with the specified size, `nr_inodes`, mode, owner and
   `nodev,nosuid,noexec,notmpcopyup`; runtime-managed mounts not writable by
   65532; cgroupfs read-only; `--ipc none` with no `/dev/shm` or mqueue; no
   bind, volume or device. Verified from host mountinfo.
8. **Resources.** `--memory` equals `--memory-swap`; `memory.swap.max = 0`;
   `pids.max = 128`; `cpu.max = 100000 100000`; ulimits `core 0`,
   `nofile 1024`, `msgqueue 0`. Each value is verified from host cgroup files,
   with exhaustion tests for each limit and for tmpfs bytes and inodes.
9. **Frame protocol and parser.** Length-prefixed frames. The existing
   snapshot limits are enforced: 500 files, 1 MiB per file, 64 MiB total,
   depth 16, 512-character paths, `MAX_DIRECTORIES` 500 and
   `MAX_TREE_INODES` 1002 (`synai/broker/snapshots.py:20-26`). The tmpfs
   `nr_inodes` value of 4096 is only a ceiling; different constants need a
   justification. A result envelope over 8 MiB is refused, never truncated.
   The helper opens entries with `O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_NOCTTY` and
   compares the `fstat` (dev, ino) with the `lstat`; `nlink > 1` is rejected
   for non-directories only; setgid directories are expected. The Broker
   decodes names as strict UTF-8, rejecting surrogates, before
   `validate_relative_path`, and re-validates every frame and hash. An import
   counts as verified only after a zero-change, host-validated readback
   (condition 6). The
   parser receives an independent review.
10. **Helper and init integrity.** Stdlib-only scripts run with
    `python3 -I -S -B` from the digest-pinned image, with label hashes equal
    to Broker constants. No subprocess or network use. Self-reported hashes
    are never evidence.
11. **Storage.** Every writable domain in the
    [domain table](../../milestones/phase-13/single-host-qualification.md#storage-recommendation),
    including core dumps (`core_pattern` pipe handling) and SysV message
    queues, is bounded in bytes and inodes with host evidence. Broker-side
    domains use the owner-preferred dedicated fixed-size filesystem, or ext4
    project quota if the inventory selects it. The registry and seal get
    their own filesystem or a hard reserve, so that a log or temp flood
    cannot exhaust registry or recovery writes; registry ENOSPC during
    recovery fails closed, with a test. Same-namespace mountinfo
    "exclusivity" is not proof: exclusivity needs a mount root owned by the
    Broker account with mode 0700 and a trusted root, a root-run host-wide
    mount enumeration in campaign 3, and an operator attestation. The
    runroot is on a bounded tmpfs.
12. **Registry transitions and recovery.** An explicit transition table with
    compare-and-set (`UPDATE … WHERE lifecycle_state = :expected`, rowcount
    == 1). Each state is written before the side effect it guards.
    `QUIESCING` and `QUIESCED` may leave only toward `EXPORTED` or to
    `QUARANTINED`. Stored values are the lowercase literals `allocating`
    (displayed as RESERVED), `created`, `started`, `import_verified`,
    `running`, `quiescing`, `quiesced`, `exported`, `terminated`, `removed`
    and `quarantined`, matching the existing registry style; uppercase names
    are display labels only. The existing `owned` stays for the legacy bind
    path, is unused in tmpfs mode, and is non-terminal. Only `removed` is
    terminal. `terminated` keeps its existing handling (not quarantined at
    restart; existing reconciliation), and `quarantined` stays quarantined
    until Package D proof. At restart, every other value, from `allocating`
    to `exported` and including `owned`, is quarantined and contained
    regardless of task state (today `synai/broker/registry.py:493-497`
    covers only `owned`/`allocating` with an uncertain task); nothing
    resumes. An `EXPORTED` artifact that exists after a crash is forensic
    evidence only: it is **never released**, and the task ends interrupted.
    An artifact from a `terminated` container whose task is not `completed`
    is never released either, matching the current `collect` refusal
    (`artifact_termination_unverified`, `synai/broker/app.py:1636-1650`).
    Releasing an `EXPORTED` artifact after a crash would need a separate,
    Core-durable reconciliation design, because
    [trust-boundary invariant 11](../trust-boundaries.md#mandatory-invariants)
    forbids replaying an uncertain `complete`.
13. **Packages.** A (stream-bound mTLS), B (process proof), C (owner-signed
    head and Core nonce, or this ADR states the same-UID limitation) and D
    (cidfile, tombstones, owner-proven absence) are complete.
14. **Refusals and evidence.** At the same call sites, a refusal at least as
    strong as `bind_source_resolution_unaccepted` is kept (`create_task`,
    `synai/broker/runtime.py:252-256`, and
    `_require_accepted_execution_source`, `runtime.py:892-901`, reached from
    `start_owned` and `execute`), and `runtime_storage_acceptance_pending` is
    kept. The unconditional `tmpfs_workspace_acceptance_pending` is added at
    every tmpfs entry point. In tmpfs mode every structured file operation is
    refused with a dedicated code (for example
    `tmpfs_file_operations_unsupported`); a helper-based file-operation mode
    would be a separate future design. This settles open item D-1. Removing
    `bind_source_resolution_unaccepted` from any active path is a separate
    owner-gated decision. Every refusal stays until campaigns 3–4 and the
    independent review exist. Fixture or offline results are never host
    evidence.

Packages A, B, C and D are defined in the
[qualification plan](../../milestones/phase-13/single-host-qualification.md#engineering-packages).

### Open owner decisions

- **D-2:** `noexec` on `/workspace` for python-small.
- Removal of the bind-source refusal (condition 14).
- The storage mechanism, chosen after campaign 1 is reviewed.

### Open questions

- **OQ-3:** pinned Podman and crun semantics: rootless `--uidmap`,
  `notmpcopyup`, `--no-hosts`, the cgroup scope layout, cgroupfs read-only.
- **OQ-4:** kernel freezer, SIGKILL delivery and zombie visibility in
  `cgroup.procs` on the host kernel.
- **OQ-5:** LXD's effective idmap, which the inventory cannot see.
- **OQ-6:** graphroot copy-up for the non-default mapping (sizing).
- **OQ-7:** persistence of the runroot across reboot.
- **OQ-8:** separating `result_bytes` (8 MiB) from `output_bytes` (1 MiB).
- **OQ-9:** Option B2 (`setns`) as the fallback if Option A fails campaign 4.
- **OQ-10:** a separate filesystem for the registry owner's UID.
- **OQ-11:** whether a file owner in the initial user namespace can change the
  ext4 project ID through `FS_IOC_FSSETXATTR` (Assumption: it can). If so,
  `prjquota` does not bound a writer running as the Broker account.

### Original conditions (superseded 2026-12-03)

The conditions as first proposed at `8aa8e1d`, kept for history and replaced
by the revised list above.

1. *Condition 1 (superseded 2026-12-03 by revised condition 1):* An owner
   decision and this ADR, superseding Option B for the single-host path.
2. *Condition 2 (superseded 2026-12-03 by revised condition 2):* An explicit
   `--uidmap`/`--gidmap` that excludes the Broker UID. Removing `keep-id`
   alone is insufficient, because the default rootless map maps container
   root to the Broker UID. Verify from host `/proc/<pid>/uid_map`; use fixed
   exec UIDs.
3. *Condition 3 (superseded 2026-12-03 by revised conditions 4–6):* Host-side
   quiescence: `cgroup.freeze`; recursive subtree enumeration and the
   `populated` check; `pidfd_send_signal` kill; cgroupfs read-only inside the
   container; a reaping init under a separate UID; the exact process set
   {init, helper} verified before, during and after export. Not a `kill(-1)`
   by the task UID.
4. *Condition 4 (superseded 2026-12-03 by revised condition 7):* `--ipc none`,
   or bounded shm/mqueue, with the mount set verified from host mountinfo.
5. *Condition 5 (superseded 2026-12-03 by revised condition 8):* Swap pinned
   to 0, with `memory.swap.max` verified.
6. *Condition 6 (superseded 2026-12-03 by revised conditions 9–10):* A
   hardened export parser: reject FIFO, socket, symlink, `nlink>1`, sparse
   files, mode-000 entries, and bad, non-NFC or colliding names;
   length-prefixed frames with a listing bound; the helper runs as
   `python -I -S` or a static binary with `--workdir /`; an independent
   parser review.
7. *Condition 7 (superseded 2026-12-03 by revised condition 13):* Package A
   (stream-bound mTLS identity) corrections.
8. *Condition 8 (superseded 2026-12-03 by revised condition 13):* Package C
   uses an owner-signed head plus a Core nonce, or this ADR states the
   limitation.
9. *Condition 9 (superseded 2026-12-03 by revised condition 13):* Package B
   process-proof conditions.
10. *Condition 10 (superseded 2026-12-03 by revised condition 14):* All
    readiness refusals stay until real-host evidence and an independent
    review exist.

## Integrity basis

Artifact integrity would rest on **quiescence**: the host proves, while the
cgroup is frozen, that only init remains, and persists that proof before the
thaw. The export checkpoints afterwards detect violations; they do not prove
their absence. The existing termination gate is kept as an additional
condition, not replaced.

*Superseded wording (2026-12-03):* "the exported tree is trusted only once
the host has proven that no task process other than the fixed {init, helper}
set exists and that set is frozen." A frozen helper cannot run, so this was
replaced by conditions 5 and 6.

## Alternatives considered

- **Option B quota staging** (the current
  [workspace decision](../../security/phase-13f-a5-workspace-architecture-decision.md)):
  reuses the A.5 mechanisms, but its three open questions above remain
  NO-GO. Not preferred for the single-host path; it remains the recorded
  decision for the strict A.5 target.
- **Host bind mount of a staging directory:** rejected; it reintroduces
  bind-source resolution and host-path identity, which are refused.
- **Host execution or LXD fallback:** rejected by the
  [trust boundaries](../trust-boundaries.md).

## Consequences

- Package 0 must change the create arguments (conditions 2–8). `repr(profile)`
  is part of the policy digest, so existing registries will be rejected with
  `registry_identity_mismatch`.
- Task-side storage bounds come from tmpfs size and inode limits charged to
  the container's memory cgroup, not from ext4 project quotas. The A.5 quota
  mechanisms are neither reused nor accepted by this path.
- Broker-side staging, logs and state still need a bounding mechanism. The
  owner prefers a dedicated fixed-size filesystem, subject to campaign 1 and
  the reviewed design, and has not authorized provisioning it (see the
  [storage recommendation](../../milestones/phase-13/single-host-qualification.md#storage-recommendation)).
- Interrupted tasks are never resumed; they are contained and reconciled.
- Nothing becomes available: production Broker and Agent Task execution remain
  NO-GO, and all existing refusals stay until host evidence and an
  independent review exist.

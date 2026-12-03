# ADR 0008: Single-host tmpfs task workspace

- **Status:** **Proposed — owner decision required; not accepted.** No owner
  decision is recorded. Until one is, the
  [Option B workspace decision](../../security/phase-13f-a5-workspace-architecture-decision.md)
  and the [A.5 matrix](../../security/phase-13f-a5-acceptance.md) remain in
  force for the existing Broker, and every readiness refusal stays.
- **Date proposed:** 2026-12-03.
- **Review so far:** Architect recommendation; Security Auditor **AGREE WITH
  CONDITIONS**. Both are static reviews by agents of the same model family,
  not an independent review. See the
  [verification record](../../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03).
- **Scope:** the [single-host path](../../milestones/phase-13/single-host-phase-13.md),
  which is itself a proposed target. Engineering work is in the
  [single-host qualification plan](../../milestones/phase-13/single-host-qualification.md).

## Context

The Broker cannot hand a workspace to a container with accepted identity
continuity. The existing runtime adapter refuses every Podman invocation and,
innermost, `bind_source_resolution_unaccepted`
(see the [concrete blocker](../../milestones/phase-13/single-host-phase-13.md#concrete-blocker)).
Option B quota staging, recorded in the workspace decision, still has open
NO-GO questions: created-state `podman cp`, pre-start rootfs identity
continuity, and overlay upper/work quota attribution. That decision document
states that a different design needs a new ADR.

Latent defects exist in the currently refused create policy
(`create_arguments`, `synai/broker/runtime.py:260-283`): `--userns keep-id:uid=65532` with
`--user 65532` runs task code as the Broker host UID (High, latent); no
`--memory-swap`; `--ipc private` gives an unbounded `/dev/shm` and
`/dev/mqueue`; the `sleep infinity` init runs as the task UID; the ordinary
`submit` path is unpinned. They are not reachable today because the path is
refused.

## Decision (proposed)

One rootless container per task, with a bounded tmpfs workspace:

- `--tmpfs /workspace:size=128m,nr_inodes=4096`; no host-project bind mount;
  `--network none`.
- Import and export go only through a fixed in-image helper,
  `synai-workspace`, using length-prefixed frames on stdin/stdout over
  `podman exec -i`. No `podman cp`.
- New registry states: `IMPORT_VERIFIED`, `QUIESCED`, `EXPORTED`.
- On restart: contain and mark interrupted; never resume.
- A new unconditional refusal, `tmpfs_workspace_acceptance_pending`, is added
  and remains until this design is accepted and qualified.

Candidate limits, proposed and **not** measured host enforcement: 1 CPU,
1 GiB memory, swap 0, 128 PIDs; workspace 128 MiB / 4,096 inodes; `/tmp`
64 MiB / 4,096 inodes; 300 s per operation; 1 MiB output. tmpfs pages are
charged to the memory cgroup, so effective workload memory is about 800 MiB
(Assumption).

## Mandatory conditions

From the Security Auditor's conditional agreement. All must hold before this
ADR can be accepted or the path qualified.

1. An owner decision and this ADR, superseding Option B for the single-host
   path.
2. An explicit `--uidmap`/`--gidmap` that excludes the Broker UID. Removing
   `keep-id` alone is insufficient, because the default rootless map maps
   container root to the Broker UID. Verify from host `/proc/<pid>/uid_map`;
   use fixed exec UIDs.
3. Host-side quiescence: `cgroup.freeze`; recursive subtree enumeration and
   the `populated` check; `pidfd_send_signal` kill; cgroupfs read-only inside
   the container; a reaping init under a separate UID; the exact process set
   {init, helper} verified before, during and after export. Not a `kill(-1)`
   by the task UID.
4. `--ipc none`, or bounded shm/mqueue, with the mount set verified from host
   mountinfo.
5. Swap pinned to 0, with `memory.swap.max` verified.
6. A hardened export parser: reject FIFO, socket, symlink, `nlink>1`, sparse
   files, mode-000 entries, and bad, non-NFC or colliding names;
   length-prefixed frames with a listing bound; the helper runs as
   `python -I -S` or a static binary with `--workdir /`; an independent
   parser review.
7. Package A (stream-bound mTLS identity) corrections.
8. Package C uses an owner-signed head plus a Core nonce, or this ADR states
   the limitation.
9. Package B process-proof conditions.
10. All readiness refusals stay until real-host evidence and an independent
    review exist.

Packages A, B and C are defined in the
[qualification plan](../../milestones/phase-13/single-host-qualification.md#engineering-packages).

## Integrity basis

Artifact integrity would rest on **quiescence**: the exported tree is trusted
only once the host has proven that no task process other than the fixed
{init, helper} set exists and that set is frozen. The existing termination
gate is kept as an additional condition, not replaced.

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

- Package 0 must change the create arguments (conditions 2–5). `repr(profile)`
  is part of the policy digest, so existing registries will be rejected with
  `registry_identity_mismatch`.
- Storage bounds come from tmpfs size and inode limits charged to the
  container's memory cgroup, not from ext4 project quotas. The A.5 quota
  mechanisms are neither reused nor accepted by this path.
- A storage-role bounding mechanism for Broker-side staging and logs is still
  needed (owner choice; see the qualification plan).
- Interrupted tasks are never resumed; they are contained and reconciled.
- Nothing becomes available: production Broker and Agent Task execution remain
  NO-GO, and all existing refusals stay until host evidence and an
  independent review exist.

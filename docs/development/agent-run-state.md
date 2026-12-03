# SynAI agent run — checkpoint

> Working state for the goal loop: scope, what this session did and what is
> next. It is **not** project status, the roadmap or an acceptance record, and
> nothing here proves a requirement passed. Authoritative sources:
> [project status](../overview/project-status.md) (summary),
> [A.5 acceptance](../security/phase-13f-a5-acceptance.md) (acceptance),
> [verification record](../history/verification/phase-13-verification.md)
> (evidence). Checkpoint history through 2026-12-01 is archived, unchanged, at
> [`history/archive/agent-run-state-through-2026-12-01.md`](../history/archive/agent-run-state-through-2026-12-01.md).

- Updated (UTC): 2026-12-03
- Goal / phase: Single-Host Decision and Campaign 1 Review (design and
  documentation only). Production Broker and Agent Task execution remain
  **NO-GO**.
- Authoritative requirements:
  [single-host qualification plan](../milestones/phase-13/single-host-qualification.md)
  ([Package A](../milestones/phase-13/single-host-qualification.md#package-a-implementation-ready-scope-design-of-record),
  [Package 0](../milestones/phase-13/single-host-qualification.md#package-0-implementation-ready-scope-design-of-record),
  [Campaign 1 status](../milestones/phase-13/single-host-qualification.md#campaign-1-status),
  [operator decisions](../milestones/phase-13/single-host-qualification.md#operator-decisions));
  [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md)
  (owner-approved conditional engineering direction; **not** security-accepted;
  [decision record](../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03),
  [mandatory conditions](../architecture/adr/0008-single-host-tmpfs-task-workspace.md#mandatory-conditions));
  [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md);
  [A.5 acceptance](../security/phase-13f-a5-acceptance.md) (matrix not copied here).
- Execution profile / authorization: design review and documentation only.
  Package A and Package 0 implementation is **not authorized yet**. No push,
  install, host, container, VM or production operation; Podman probes, host
  changes and LXD work are deferred by the owner. No VM approval manifest
  exists.
- Local git: `main`; base HEAD `d510af6d60b38007a6de219abb5c9cbe1847865b`
  (CI run 47046935411). Uncommitted documentation edits by the Documentation
  agent: `docs/history/verification/phase-13-verification.md` (new top entry),
  `docs/overview/project-status.md`, `docs/overview/roadmap.md`,
  `docs/architecture/adr/0008-single-host-tmpfs-task-workspace.md`,
  `docs/milestones/phase-13/{single-host-qualification,single-host-phase-13,phase-13f-e-agent-tasks}.md`,
  plus this checkpoint. Commit SHA: **pending local commit (QA)**; not pushed.
  This checkpoint writer had no shell and did not run `git status`; the file
  list is from the delegation brief (Unverified claim until QA confirms).

## Verified changes since preceding checkpoint

Results below were reported by other agents this session; this checkpoint
writer did not re-execute them. The preceding checkpoint's change set (F1
fix, inventory script, ADR 0008, plan) is now commit `d510af6`. Details:
[`d510af6` verification entry](../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03).

| Change / commit or diff reference | Tests or review actually executed | Result / evidence |
| --- | --- | --- |
| Baseline `d510af6` | CI run 47046935411, observed by DevOps from job logs (not run locally) | 4/4 jobs success: `tests` 1364 tests, OK (skipped=31; per-skip breakdown not recorded); `frontend` 68 vitest passed; `deterministic-native` and `toolcache-trust-diagnostic` success |
| Owner decisions recorded (ADR 0008 decision record, plan "Operator decisions") | None (owner statements) | Single-host path adopted; ADR 0008 conditional engineering direction, not security-accepted; dedicated fixed-size filesystem preferred, not provisioned; Podman probes, host changes, LXD deferred |
| Campaign 1 | None | No operator evidence in the checkout; nothing reviewed; no host capability confirmed |
| Package A design (stream-bound mTLS: asyncio `start_tls` + h11) and ADR 0008 / Package 0 / storage design | Architect designs; Security Auditor static review iteration 1 | "Yes with required changes". A: 0C/0H/2M/5L/5I. Package 0: 0C/0H/7M/7L/4I. Folded into ADR 0008 conditions and the plan's designs of record |
| Same designs, after doc integration | Security Auditor re-review iteration 2; fixes iteration 3 (remediation limit reached) | All 21 findings resolved; no new Medium or higher; "yes, acceptable as the offline implementation basis". 3 Low + 2 Info clarifications fixed in iteration 3. **Unverified claim:** iterations 2–3 are not yet recorded in the verification entry, which reports iteration 1 only |
| Uncommitted docs listed above | None yet; QA check pending | `python scripts/check_docs.py` **Not run** |

All reviewers: "Claude by Anthropic", version not verifiable. Not an
independent-model review. No production source changed; no host commands ran.

13F-E classification: Implemented — yes; Offline CI verified — yes, at
`d510af6`; Independently security reviewed — no; Host qualified — no;
Production accepted — no.

## Next executable tasks (ordered, concise)

1. QA: run `python scripts/check_docs.py` and commit the documentation set
   locally; record the SHA (currently pending local commit (QA)). Then record
   the CI run for that commit in the verification record.
2. Owner (external decision): authorize the Package A offline implementation
   and settle its four decisions: keep both reconcile refusals (recommended);
   keep the refusal code `broker_peer_pinning_unavailable` (recommended);
   single pin with downtime rotation (recommended); `h11>=0.16,<0.17` as a
   direct dependency. Then implement offline against the
   [design of record](../milestones/phase-13/single-host-qualification.md#package-a-implementation-ready-scope-design-of-record);
   verification: focused fixture tests + full discovery + CI; all listed
   refusals stay intact.
3. Owner (independent of 2): supply Campaign 1 evidence as exact authorized
   file paths or a reviewed, redacted summary in the checkout; then review it
   against the [checklist](../milestones/phase-13/single-host-qualification.md#campaign-1-status).
4. After Campaign 1 review: owner chooses the storage mechanism; Package 0
   implementation authorization. Then B, C, D; campaigns 2–8 each need exact
   approval ([campaigns](../milestones/phase-13/single-host-qualification.md#qualification-campaigns)).

## Blocked and unverified

- Independent-model review gate: **OPEN**; required for 13F-E acceptance,
  ADR 0008 security acceptance, Campaign 2 and each package.
- Open owner decisions: the four Package A decisions (task 2); D-2 `noexec`
  on `/workspace`; M5 removal of `bind_source_resolution_unaccepted` from any
  active path (separately gated, not part of Package 0); storage mechanism
  (after Campaign 1); Campaign 1 evidence delivery route.
- Deferred by owner: Podman probes (`podman --version`/`info`), host
  modifications, LXD operations, unrelated repository maintenance.
- Campaign 2: not passed (owner decision is conditional direction only; no
  independent review).
- Local Broker fixture tests (carried forward): fail with "Filesystem
  ancestor is untrusted" because `/tmp` is `nobody:nogroup 1777`.
  Environmental; do not relax the check.
- Local native build (carried forward): headers absent; rely on the
  `deterministic-native` CI job.
- Carried forward, not re-verified this session:
  `tests/test_broker_registry_owner_vfs.py` 2 local failures ("cannot load the
  pinned VFS"), root cause undiagnosed; `check_docs.py` `path_mentions` lacks
  `..` containment (Informational); owner decisions on `LICENSE`/`NOTICE`,
  tracked `web/node_modules/`, unreferenced `prompts/` and `results/`.
- Low finding, carried forward (not re-checked this session;
  `.github/agents/orchestrator.agent.md:98`): the "add a narrowly scoped approval rule" option lacks limits
  (owner-only, exact command and task, removed afterwards, never for VM, host,
  privileged, container, destructive or production operations). Owner decision.
- All host, runtime and production gates: external approval and live
  evidence required.

## Next action after resuming

Re-read `git status --short --branch` and `git log -2 --oneline`; confirm the
QA commit directly follows `d510af6` and replace "pending local commit (QA)"
with its SHA. Then the one next task: the owner authorizes the Package A
offline implementation and settles its four decisions (task 2). Independently
and in parallel, the owner supplies the Campaign 1 evidence (task 3).

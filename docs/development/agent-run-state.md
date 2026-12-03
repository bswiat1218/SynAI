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
- Goal / phase: Single-Host Qualification Readiness, Stages 1–6 (plan and
  readiness only). Production Broker and Agent Task execution remain
  **NO-GO**.
- Authoritative requirements:
  [single-host qualification plan](../milestones/phase-13/single-host-qualification.md)
  (packages 0/A–D, inventory, campaigns 1–8);
  [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md)
  (Proposed; 10 mandatory conditions);
  [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md);
  [A.5 acceptance](../security/phase-13f-a5-acceptance.md) (matrix not copied here).
- Execution profile / authorization: offline code, tests and documentation
  only. Package implementation is **not authorized yet**. No push, install,
  host, container, VM or production operation; no VM approval manifest exists.
- Local git: `main`; baseline HEAD `8aa8e1d` equals `origin/main`. The
  previous checkpoint listed the changes committed in `8aa8e1d` as
  uncommitted; that was stale and is superseded here (its text remains in Git
  history). This session's change set is committed locally as the single commit directly after 8aa8e1d (not pushed); see `git log -1`.

## Verified changes since preceding checkpoint

Results below were reported as Verified this session by other agents; this
checkpoint writer did not re-execute them. Exact commands:
[verification record](../history/verification/phase-13-verification.md).

| Change / commit or diff reference | Tests or review actually executed | Result / evidence |
| --- | --- | --- |
| Baseline `8aa8e1d` | CI run 47034633714 | 4/4 jobs succeeded; 1352 tests, 31 skipped, OK |
| `synai/intelligence/worker.py`: F1 fix, owner-aware retained-custody refusal (same task → `worker_cleanup_unresolved`, otherwise `worker_custody_held`). Committed locally as the single commit directly after 8aa8e1d (not pushed); see `git log -1` | `RealWorkerTests` (4 new F1 tests in `tests/test_production_tasks.py`); `test_production_tasks` + `test_web_production_tasks` + `test_index_worker`; Security Auditor static reviews: original Core review found F1; re-review after fix iteration 1; fix iteration 2 made the check owner-aware; final re-review (iteration 3); Code Reviewer review of the full change set | 8 OK; 170 OK. Re-review after iteration 1: no Medium or higher. Final re-review: no Medium or higher; its one Low (untested admitted-path tool call) closed by a 4th test. Code Reviewer: no Medium or higher; inventory-script Lows fixed with `curl -q`, a 10 s timeout and an allowlist guard; a second re-review led to the exact command-list pin (8 tests OK) |
| `scripts/single_host_inventory.sh` (new, read-only) and `tests/test_single_host_inventory.py` (new guard tests). Committed locally as the single commit directly after 8aa8e1d (not pushed); see `git log -1` | `tests/test_single_host_inventory.py` | 8 OK; final guard pins the exact command list. Final script sha256 `bd9b0ce88061f5f72a459b8788af9348ecb78d7bf32c8b2e732bb1e345c62ebb`. Not run on the host |
| New ADR 0008 (Proposed); new single-host qualification plan; updates to project status, roadmap, verification record, 13F-E note, single-host-phase-13, milestones README, index and testing. Committed locally as the single commit directly after 8aa8e1d (not pushed); see `git log -1` | Design review | AGREE WITH CONDITIONS (10 conditions in ADR 0008) |
| Bounded static reviews, Core and Broker | Security Auditor | Completed; same model family (Anthropic Claude, version not verifiable). Not independent-model review |

13F-E classification: Implemented — yes; Offline CI verified — yes, at
`8aa8e1d`; Independently security reviewed — no; Host qualified — no;
Production accepted — no.

## Next executable tasks (ordered, concise)

1. Owner: decide on ADR 0008 and adoption of the single-host path; run
   `scripts/single_host_inventory.sh` on the server with the
   evidence-retention steps in its header. External operator action.
2. After commit: record the CI run for the new commit in the verification
   record.
3. Package A (stream-bound mTLS identity), then 0 (tmpfs adapter), B
   (physical custody), C (protected history), D (exact-allocation recovery):
   [packages](../milestones/phase-13/single-host-qualification.md#engineering-packages).
   None implemented; each needs implementation authorization, then
   independent review.
4. Campaigns 1–8: none executed;
   [campaigns](../milestones/phase-13/single-host-qualification.md#qualification-campaigns).
   Each host operation needs exact approval.

## Blocked and unverified

- Independent-model review: **not established**; unresolved gate for 13F-E
  acceptance and the packages.
- Operator decisions: adopt single-host path and ADR 0008; choose the
  storage-role bounding mechanism; approve `podman info`/`--version`
  (possible storage write).
- Local Broker fixture tests: fail with "Filesystem ancestor is untrusted"
  because `/tmp` is `nobody:nogroup 1777`. Environmental; do not relax the
  check.
- Local native build: headers absent; rely on the `deterministic-native` CI job.
- Carried forward from 2026-12-02, not re-verified this session:
  `tests/test_broker_registry_owner_vfs.py` 2 local failures ("cannot load the
  pinned VFS"), root cause undiagnosed; `check_docs.py` `path_mentions` lacks
  `..` containment (Informational); owner decisions on `LICENSE`/`NOTICE`,
  tracked `web/node_modules/`, unreferenced `prompts/` and `results/`.
- Low finding, still open (Verified: `.github/agents/orchestrator.agent.md:98`
  unchanged): the "add a narrowly scoped approval rule" option lacks limits
  (owner-only, exact command and task, removed afterwards, never for VM, host,
  privileged, container, destructive or production operations). Owner decision.
- All host, runtime and production gates: external approval and live
  evidence required.

## Next action after resuming

Re-read `git status --short --branch` and reconcile it with this checkpoint
(confirm `git log -1` is the single commit after 8aa8e1d). Then: the owner reviews and
decides on ADR 0008 and the single-host path, and runs
`scripts/single_host_inventory.sh` on the server with the evidence-retention
steps in its header.

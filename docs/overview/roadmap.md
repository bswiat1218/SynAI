# Roadmap

Past, current and future milestones for SynAI, reconstructed from the retained
phase records, the source tree and Git history. Completion labels follow
[terminology](terminology.md#status-vocabulary). This page links to evidence;
it does not create any. Current readiness is summarized in
[project status](project-status.md).

## Objectives

SynAI began as a local Ollama coding agent and became, in Phase 13, a
self-hosted distributed platform. The goals recorded in the
[architecture baseline](../architecture/synai-2.0.md#1-goals-and-non-goals) are:

- an authenticated browser control plane for chat and metadata;
- projects identified independently of any host path, with source captured as
  explicit, bounded, immutable snapshots;
- task execution confined to an independently restricted Broker, never Core or
  the Client Agent;
- preserved provenance and fail-closed behaviour under ambiguity;
- continued readability of historical conversation, task and memory data.

The practical target is a **usable supervised coding workflow on one personal
host**; see [the criteria below](#criteria-for-a-usable-autonomous-coding-workflow).

## How to read the status columns

"Reported" is what a retained record or commit says. "Current evidence" is
what can be shown today. For Phases 0–12 there are no per-phase acceptance
records; their modules still have unit tests that run in CI, which is offline
verification of those tests only.

## Phases 0–12: coding-agent backend

Design record: [coding-agent backend](../architecture/components/coding-agent-backend.md).
Mapping to the distributed design: [phase compatibility](../architecture/phase-compatibility.md).
Implemented between 2026-10-04 and 2026-10-09 (commits `93e154b` through `6237bf2`).

| Phase | Scope | Reported | Current evidence |
| --- | --- | --- | --- |
| 0 | Ollama provider, conversation history, agent and tool contracts, execution-backend protocol | Implemented | Unit tests in CI. `Agent` is used by Browser Chat with tools disabled |
| 1 | Task state machine and checkpoints | Implemented | Unit tests in CI |
| 2 | Repository intelligence (bounded index) | Implemented | Unit tests in CI. Reused through the snapshot index/context worker |
| 3 | Context engine | Implemented | Unit tests in CI. Reused through the worker |
| 4 | Planning engine | Implemented | Unit tests in CI. Reused by the offline task runner |
| 5 | Coding-agent execution runtime | Implemented | Unit tests in CI. Local engine only; no entry point |
| 6 | Verification engine | Implemented | Unit tests in CI. Reused by the offline task runner |
| 7 | Bounded repair loop | Implemented | Unit tests in CI. Failure classifier reused by the task runner |
| 8 | Read-only review engine | Implemented (`5bfb9cb`) | Unit tests in CI. Reused by the task runner |
| 9 | Git inspection, task changes, safe checkpoints | Implemented (`6b68a93`) | Unit tests in CI. Local only |
| 10 | Autonomy policy | Implemented (`090031e`) | Unit tests in CI. Production tasks accept `supervised` only |
| 11 | Deterministic model routing | Implemented (`f005c1d`) | Unit tests in CI. Reused by the task runner; Chat does not use it |
| 12 | Persistent project memory | Implemented (`d8410d1`) | Unit tests in CI. Opt-in, path-bound; no migration to logical projects |

Caveats:

- The terminal interface and bundled editor that originally drove these phases
  were removed in [Phase 13F-0](../milestones/phase-13/phase-13f-0-cleanup.md).
  The local `CodingAgentRuntime` therefore has no supported entry point.
- "Reused" means the offline Phase 13F-B task runner calls the component. That
  runner is not constructed in an ordinary launch.
- The only retained whole-suite baseline from this period is in the
  coding-agent backend document and predates Phase 1.

## Phase 13: distributed web platform

| Sub-phase | Scope | Record | Status |
| --- | --- | --- | --- |
| 13A | Web migration plan and architecture realignment | Plan copies were removed in 13F-0; no record is retained | Unknown. Superseded by the [architecture baseline](../architecture/synai-2.0.md) and ADRs |
| 13B | FastAPI foundation, single-user auth, legacy project registry, data-root lock, React shell | [13B](../milestones/phase-13/phase-13b-web.md) | Implemented, offline verified, enabled |
| 13C | Logical projects, device pairing, signed device requests, immutable snapshots, read-only index adapter | [13C](../milestones/phase-13/phase-13c-distributed.md) | Implemented, offline verified, enabled |
| 13D | Browser Chat, event streams, Command Center and Workbench | [13D](../milestones/phase-13/phase-13d-web-chat.md) | Implemented, integration verified (recorded acceptance run), enabled |
| 13E | Linux Client Agent | [13E](../milestones/phase-13/phase-13e-client-agent.md) | Implemented, offline verified, enabled |
| 13F-0 | Removal of the terminal interface, bundled editor and direct-host backend | [13F-0](../milestones/phase-13/phase-13f-0-cleanup.md) | Complete (merged as #1) |
| 13F-A | Isolated Sandbox Broker service | [13F-A](../milestones/phase-13/phase-13f-a-sandbox-broker.md) | Implemented, offline verified. Cannot start without unprovisioned storage; readiness false on every path. Not host qualified |
| 13F-A.1 | Broker acceptance matrix (mTLS, claims, snapshot grant, leases) | [13F-A, final section](../milestones/phase-13/phase-13f-a-sandbox-broker.md#phase-13f-a1-acceptance-matrix) | Unit rows pass; runtime rows blocked |
| 13F-A.2 | Broker host qualification package | [A.2 package](../security/phase-13f-a2-qualification.md) | Recorded as not ready; no independent review |
| 13F-A.5 | Quota-aware task workspace, storage accounting, registry custody, supervision, native inspector prototypes | [A.5 matrix](../security/phase-13f-a5-acceptance.md), [workspace decision](../security/phase-13f-a5-workspace-architecture-decision.md) | Offline work only. No row production accepted. Disposable-VM qualification not authorized |
| Single-host reassessment | Narrower completion path for one personal host | [Single-host path](../milestones/phase-13/single-host-phase-13.md), [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md) | Adopted by the owner as the product development target on 2026-12-03 ([decision record](../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03)); ADR 0008 a conditional engineering direction, not security-accepted; not host qualified. Does not amend the A.5 matrix |
| Snapshot hardening and worker | Journaled snapshot commits, storage accounting, supervised index/context worker | [Worker](../architecture/components/index-context-worker.md), [verification record](../history/verification/phase-13-verification.md) | Implemented, offline verified |
| 13F-B | Production task authority, claim ledger, Broker adapter, task runner | [13F-B](../milestones/phase-13/phase-13f-b-production-task-authority.md) | Implemented, offline verified against a Broker double. Not enabled |
| 13F-C | Core→Broker mTLS transport | [13F-C](../milestones/phase-13/phase-13f-c-broker-transport.md) | Implemented, offline verified: protocol integration over loopback mTLS with test PKI against a Broker execution double. Not reachable |
| 13F-D | Exact-allocation cleanup and operator reconciliation | [13F-D](../milestones/phase-13/phase-13f-d-reconciliation.md) | Implemented, offline verified. Release refused under NO-GO |
| **13F-E** | **Agent Task API and workbench** | [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md) | **Current.** Implemented; offline acceptance not accepted; execution NO-GO |
| 13G | Client-side patch application | Named in the [workspace decision](../security/phase-13f-a5-workspace-architecture-decision.md) | Planned; no design record of its own |
| 13H | Mentioned once in the 13F-A record, without a definition | None | Unknown |

### Two Phase 13 targets

Phase 13 carries two distinct completion targets. Neither cancels the other.

- **Strict A.5 qualification** (the original target, **in force** for the
  existing Broker implementation and its mechanisms): ext4 project quotas, a
  privileged native inspector, a protected SQLite registry owner, exact
  writable-layer accounting and isolated-VM campaigns. Its requirements live
  only in the [A.5 matrix](../security/phase-13f-a5-acceptance.md). Its
  refusals are the only gates on the Broker that exists today.
- **Single-host completion** (the working path, **adopted by the owner on
  2026-12-03 as the product development target**; not host qualified, and
  its runtime design, ADR 0008, is not security-accepted): a single task
  container with a bounded workspace behind the existing Broker, for one user
  on one host. A different bounded-storage design may make some A.5
  mechanisms unnecessary, but it cannot reuse their acceptance or bypass
  their checks, and must demonstrate the same essential properties under its
  own review.

## Current milestone and dependencies

13F-E is the last offline control-plane step. What remains, in order:

| # | Step | Kind | State |
| --- | --- | --- | --- |
| 1 | Accept 13F-E offline: trusted CI on the exact commit, independent review, decisions on the documented custody and history-anchoring dependencies | Offline, review | CI observed green at `d510af6`, which includes the F1 fix ([run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411), 2026-12-03; [verification entry](../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03)); earlier at `8aa8e1d` (run 47034633714); independent review and decisions open; not accepted |
| 2 | Read-only host inventory | Host, operator-approved | Campaign 1: awaiting operator evidence; not reviewed; no host capability is confirmed. Script `scripts/single_host_inventory.sh` prepared ([campaign 1 status](../milestones/phase-13/single-host-qualification.md#campaign-1-status)) |
| 3 | Runtime workspace design: import, export, storage bounds, process ownership | Engineering, then review | [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md) approved by the owner as a conditional engineering direction (2026-12-03); not security-accepted. Implementation-ready designs of record for packages A and 0 in the [qualification plan](../milestones/phase-13/single-host-qualification.md#engineering-packages), reviewed only by same-family agents; implementation not started; the current Broker refuses by design |
| 4 | Broker isolation, limits, storage and recovery evidence on a real runtime | Host, explicit approval | Blocked on 2 and 3 |
| 5 | Real-host mTLS handshake and exact-allocation cleanup proof, including stream-bound leaf pinning | Engineering, then host | Partly blocked on 4: the mTLS handshake ([campaign 6](../milestones/phase-13/single-host-qualification.md#qualification-campaigns)) needs campaign 3 and package A; cleanup proof (campaign 7) needs campaigns 4–6 |
| 6 | First disposable end-to-end task, independently reviewed | Host, explicit approval | Blocked on 5 |
| 7 | Client patch application (13G): artifact and receipt format, local preview, consent, preimage checks | Design, engineering | Planned |
| 8 | End-to-end qualification and enabling the Agent Task workbench | Host, owner decision | Blocked on all above |

Details: [first-task prerequisites](../milestones/phase-13/phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites) and the [single-host implementation order](../milestones/phase-13/single-host-phase-13.md#dependency-ordered-implementation).

## Future functional milestones

Recorded as later work, none started:

- Multiple simultaneous tasks.
- Network-enabled task workloads.
- Broader language and image matrices; automatic image updates.
- Project-memory association or migration to logical projects (preview only today).
- Multi-user access control.
- Non-Linux clients, remote workers and GPU targets.

## Criteria for a usable autonomous coding workflow

The definition is the
[single-host acceptance tests](../milestones/phase-13/single-host-phase-13.md#single-host-acceptance-tests);
this list only names its scenarios and carries no status of its own. Each
must hold on the real host, with independent observation where that table
requires it:

- a complete task, from approved request to provenance-bound diff;
- plan and operation denial with zero Broker side effects, and Chat never
  invoking a tool;
- isolation observed on the live runtime;
- CPU, memory, process, byte and inode limits holding under pressure;
- time and output bounds;
- cancellation and worker or Broker death;
- restart of Core and Broker without replay;
- snapshot storage accounting, expiry races and crash recovery;
- bounded repair and read-only review;
- client patch application only with local consent;
- cleanup proven after every outcome.

None of these has been demonstrated on a real host.

## Updating the roadmap

Change a status only with evidence you can link: a commit, a CI run, a
verification entry or an acceptance record. Do not mark a host or production
step complete from offline tests.

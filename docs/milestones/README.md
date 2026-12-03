# Milestones

Records of what each phase required and delivered. A milestone record is
written at the time of the milestone: read its status line and the banner at
its top before treating any statement as current. For the present state, use
[project status](../overview/project-status.md); for the sequence, the
[roadmap](../overview/roadmap.md).

## Phases 0–12

There are no per-phase milestone records for the coding-agent backend. Its
design record is the
[coding-agent backend](../architecture/components/coding-agent-backend.md)
document, and its relation to the distributed design is in
[phase compatibility](../architecture/phase-compatibility.md).

## Phase 13

| Record | What it is | Read it for |
| --- | --- | --- |
| [13B: web foundation](phase-13/phase-13b-web.md) | Milestone record | Core service design, authentication, the legacy project registry, the data-root lock and workspace coordinator |
| [13C: distributed foundation](phase-13/phase-13c-distributed.md) | Milestone record | Logical identities, pairing, signed device requests, snapshot format and limits |
| [13D: Browser Chat and Command Center](phase-13/phase-13d-web-chat.md) | Milestone record with acceptance results | Chat and event streams, browser acceptance procedure and results |
| [13E: Linux Client Agent](phase-13/phase-13e-client-agent.md) | Milestone record and current user guide | Installing, pairing and using `synai-client` |
| [13F-0: cleanup](phase-13/phase-13f-0-cleanup.md) | Acceptance record | What was removed with the terminal interface |
| [13F-A: Sandbox Broker](phase-13/phase-13f-a-sandbox-broker.md) | Milestone record, A.5 engineering narrative, A.1 matrix | Broker service boundary, storage and quota design, registry recovery, provisioning proposal |
| [Single-host completion path](phase-13/single-host-phase-13.md) | Proposed target and working plan | What exists, the recommended runtime path, ordered steps and acceptance tests for one host |
| [Single-host qualification plan](phase-13/single-host-qualification.md) | Plan; nothing executed or accepted | Engineering packages 0/A/B/C/D, the read-only host inventory, campaigns 1–8 and operator decisions |
| [13F-B: production task authority](phase-13/phase-13f-b-production-task-authority.md) | Milestone record | Task state machine, approvals, Broker adapter, first-task prerequisites |
| [13F-C: Broker transport](phase-13/phase-13f-c-broker-transport.md) | Milestone record | mTLS transport, credential files, failure classification |
| [13F-D: reconciliation](phase-13/phase-13f-d-reconciliation.md) | Milestone record | Exact-allocation cleanup evidence and the operator workflow |
| [13F-E: Agent Task API and workbench](phase-13/phase-13f-e-agent-tasks.md) | **Current milestone** | Task routes, workbench behaviour, custody rules and open gates |

Security acceptance for Phase 13F-A lives outside this directory, at stable
paths, in [security records](../security/README.md).

### Reading guide to Phase 13

Phase 13 is security-sensitive and its records overlap. To answer a specific
question:

| Question | Go to |
| --- | --- |
| What is the proposed plan to finish, for one personal host? | [Single-host completion path](phase-13/single-host-phase-13.md) |
| What is the original strict qualification target, still in force for the existing Broker? | [A.5 acceptance](../security/phase-13f-a5-acceptance.md) and the [workspace decision](../security/phase-13f-a5-workspace-architecture-decision.md) |
| Which A.5 requirement is accepted? | The [A.5 matrix](../security/phase-13f-a5-acceptance.md#matrix), and nowhere else |
| What offline implementation and test evidence exists? | The [verification record](../history/verification/phase-13-verification.md) |
| How far has Agent Task integration progressed? | [13F-B](phase-13/phase-13f-b-production-task-authority.md), [13F-C](phase-13/phase-13f-c-broker-transport.md), [13F-D](phase-13/phase-13f-d-reconciliation.md), [13F-E](phase-13/phase-13f-e-agent-tasks.md) |
| What blocks the runtime and storage? | [Single-host path: concrete blocker](phase-13/single-host-phase-13.md#concrete-blocker) and the matrix rows for runtime workspace and Podman storage |
| What is required of the registry and process custody? | [13F-A: registry trust](phase-13/phase-13f-a-sandbox-broker.md#high-3-registry-trust-and-operator-recovery), [13F-D](phase-13/phase-13f-d-reconciliation.md) and the matrix rows for SQLite VFS and supervisor |
| What must happen on a real host, and in what order? | [Single-host qualification plan](phase-13/single-host-qualification.md#qualification-campaigns) for the proposed single-host path; [first-task prerequisites](phase-13/phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites) and the [qualification package](../security/phase-13f-a5-acceptance.md#consolidated-disposable-vm-qualification-package--not-authorized) |
| What stops this being operational? | [Project status: critical blockers](../overview/project-status.md#critical-blockers) |

### Not yet recorded

- **13G, client patch application.** Named in the workspace decision; no
  milestone record exists.
- **13H.** Mentioned once in the 13F-A record, without a definition.
- **13A.** The plan copies were removed in 13F-0; nothing is retained.

## Adding a milestone record

Put it in the phase directory, give it a status line that distinguishes
implemented, offline verified, host qualified and production accepted, link
to the verification entries instead of copying results, and add it to this
table and to the [roadmap](../overview/roadmap.md).

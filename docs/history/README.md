# History

Records kept so that past decisions, test outcomes and qualification attempts
can be reconstructed. Nothing here describes the current state by itself:
check the date and commit of an entry, then compare with
[project status](../overview/project-status.md).

## Contents

| Location | Contents |
| --- | --- |
| [`verification/phase-13-verification.md`](verification/phase-13-verification.md) | Phase 13 verification record: executed commands, pass, fail and skip counts, failed attempts, review findings and blockers. **Newest entry first.** Still appended to |
| [`archive/agent-run-state-through-2026-12-01.md`](archive/agent-run-state-through-2026-12-01.md) | The accumulated goal-loop checkpoint from 2026-11-27 to 2026-12-01, archived unchanged apart from link targets. The live checkpoint is [`development/agent-run-state.md`](../development/agent-run-state.md) |
| [`archive/copilot-customization-overlay-install.md`](archive/copilot-customization-overlay-install.md) | The original Copilot customization ZIP-overlay installation record, superseded on 2026-12-01 by [Copilot development agents](../development/copilot-setup.md) |

Durable decisions are not history: ADRs stay in
[`architecture/adr/`](../architecture/adr/), and security acceptance records
stay in [`security/`](../security/README.md).

## Rules for this directory

- Entries are evidence of what happened at a stated commit, date and
  environment. Do not edit a past result to match the present.
- Add new verification entries at the top, with exact commands and outcomes.
- Keep failures, reversals and unresolved findings.
- An entry may be corrected only by a later, dated entry that says what it
  supersedes.

## Relocated documents

On 2026-12-01 the documentation was reorganized by purpose. Clickable links
were updated everywhere. Path mentions written as plain text inside
historical entries were deliberately left as they were written; use this
table to resolve them.

| Former path | Current path |
| --- | --- |
| `COPILOT_SETUP.md` | [`docs/development/copilot-setup.md`](../development/copilot-setup.md) |
| `docs/agent-architecture.md` | [`docs/architecture/components/coding-agent-backend.md`](../architecture/components/coding-agent-backend.md) |
| `docs/development/index-context-worker.md` | [`docs/architecture/components/index-context-worker.md`](../architecture/components/index-context-worker.md) |
| `docs/development/phase-13-verification.md` | [`docs/history/verification/phase-13-verification.md`](verification/phase-13-verification.md) |
| `docs/development/single-host-phase-13.md` | [`docs/milestones/phase-13/single-host-phase-13.md`](../milestones/phase-13/single-host-phase-13.md) |
| `docs/development/agent-run-state.md` (content through 2026-12-01) | [`docs/history/archive/agent-run-state-through-2026-12-01.md`](archive/agent-run-state-through-2026-12-01.md) |
| `docs/phase-13b-web.md` | [`docs/milestones/phase-13/phase-13b-web.md`](../milestones/phase-13/phase-13b-web.md) |
| `docs/phase-13c-distributed.md` | [`docs/milestones/phase-13/phase-13c-distributed.md`](../milestones/phase-13/phase-13c-distributed.md) |
| `docs/phase-13d-web-chat.md` | [`docs/milestones/phase-13/phase-13d-web-chat.md`](../milestones/phase-13/phase-13d-web-chat.md) |
| `docs/phase-13e-client-agent.md` | [`docs/milestones/phase-13/phase-13e-client-agent.md`](../milestones/phase-13/phase-13e-client-agent.md) |
| `docs/phase-13f-0-cleanup.md` | [`docs/milestones/phase-13/phase-13f-0-cleanup.md`](../milestones/phase-13/phase-13f-0-cleanup.md) |
| `docs/phase-13f-a-sandbox-broker.md` | [`docs/milestones/phase-13/phase-13f-a-sandbox-broker.md`](../milestones/phase-13/phase-13f-a-sandbox-broker.md) |
| `docs/phase-13f-b-production-task-authority.md` | [`docs/milestones/phase-13/phase-13f-b-production-task-authority.md`](../milestones/phase-13/phase-13f-b-production-task-authority.md) |
| `docs/phase-13f-c-broker-transport.md` | [`docs/milestones/phase-13/phase-13f-c-broker-transport.md`](../milestones/phase-13/phase-13f-c-broker-transport.md) |
| `docs/phase-13f-d-reconciliation.md` | [`docs/milestones/phase-13/phase-13f-d-reconciliation.md`](../milestones/phase-13/phase-13f-d-reconciliation.md) |
| `docs/phase-13f-e-agent-tasks.md` | [`docs/milestones/phase-13/phase-13f-e-agent-tasks.md`](../milestones/phase-13/phase-13f-e-agent-tasks.md) |

Unchanged paths: everything under `docs/security/`, `docs/architecture/adr/`,
and `docs/architecture/{synai-2.0,trust-boundaries,protocols,phase-compatibility}.md`.

Earlier removals are recorded in
[Phase 13F-0](../milestones/phase-13/phase-13f-0-cleanup.md): the superseded
Phase 13A plan copies under `docs/architecture/history/` were deleted then
and are retained only in Git history.

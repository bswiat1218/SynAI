# Contributing and documentation maintenance

Working rules for changing SynAI and for keeping its documentation accurate.
Scoped rules for Copilot agents are in
[`.github/copilot-instructions.md`](../../.github/copilot-instructions.md) and
[`.github/instructions/`](../../.github/instructions/); this page is the
human-readable companion and does not override them.

## Before you change anything

1. Inspect `git status --short --branch`, HEAD and recent commits. Do not
   assume the checkout is clean or matches GitHub. Preserve existing work,
   including untracked files.
2. Read in this order, stopping when you have what the change needs:
   1. Repository instructions.
   2. The [documentation index](../index.md).
   3. [Project status](../overview/project-status.md).
   4. The relevant architecture page, starting from the
      [system overview](../architecture/system-overview.md).
   5. The relevant [milestone record](../milestones/README.md).
   6. The applicable [security and acceptance records](../security/README.md).
   7. The source and its tests.
3. Prefer a small, reviewable change within the existing architecture.

## Boundaries that changes must keep

Stated in full in [trust boundaries](../architecture/trust-boundaries.md).

- Chat stays separate from Agent Tasks and never executes tools.
- Core gains no container-runtime socket, host execution or client
  filesystem mutation authority.
- Fail-closed refusals, readiness checks and approval gates are not weakened
  to make a test pass.
- The retired terminal interface is not recreated.

## Authorization

Instructions, Autopilot, test fixtures and passing tests are not consent for
privileged installation, VM provisioning, host disk or quota changes, identity
changes, container execution or a production launch. Those need independently
verified approval of the exact environment and operation. When approval or a
real runtime is missing, continue independent work and report the gate as
blocked.

## Tests

Add or update `unittest` coverage for changed behaviour, run the focused
test, then the wider suite when applicable. See [testing](testing.md). For
task, snapshot, registry, authorization and Broker code, test refusals,
malformed input, cancellation, replay and crash recovery explicitly.

## Documentation maintenance

### Where things go

| Content | Location |
| --- | --- |
| What the system is and how it fits together | `docs/overview/`, `docs/architecture/` |
| A decision and its rationale | A new ADR in `docs/architecture/adr/` |
| How to build, test and contribute | `docs/development/` |
| How to run and configure | `docs/operations/` |
| Security requirements and acceptance | `docs/security/` |
| What a milestone required and delivered | `docs/milestones/` |
| Executed test results and review findings | `docs/history/verification/` |
| Superseded material | `docs/history/archive/` |
| Session working state | `docs/development/agent-run-state.md` |

### Rules

1. **Update documentation with the code.** A change that alters behaviour,
   configuration, a route, a limit or a refusal updates the affected page in
   the same change.
2. **Update [project status](../overview/project-status.md) when a capability
   materially changes state**, and only then.
3. **Change roadmap status only with evidence** you can link: a commit, a CI
   run, a verification entry or an acceptance record.
4. **Keep detailed test results in the verification record.** Summaries link
   to it.
5. **Link to authoritative requirements; do not copy them.** The A.5 matrix
   exists once, in
   [`phase-13f-a5-acceptance.md`](../security/phase-13f-a5-acceptance.md).
   Never create a second acceptance matrix or ledger.
6. **Preserve history when superseding.** Mark the old text as superseded
   and point to its replacement, or move the file to `docs/history/archive/`
   and add it to the relocation table in the
   [history index](../history/README.md). Do not delete failed results,
   negative findings, declined proposals or unresolved risks.
7. **Do not add a new top-level status document for a task.** Session
   progress belongs in the run-state checkpoint; durable facts belong in the
   existing pages.
8. **Use the status vocabulary** in
   [terminology](../overview/terminology.md#status-vocabulary). Do not write
   "works", "done" or "ready" for something that is implemented but not
   enabled, or verified only offline.
9. **Do not rewrite a past result as current.** Quote the commit, date and
   environment it applies to.
10. **Run `python scripts/check_docs.py`** after moving or renaming a
    document or heading.

### The run-state checkpoint is not project documentation

[`agent-run-state.md`](agent-run-state.md) is the goal-loop working
checkpoint: scope, what was done this session, what is next. It is not the
roadmap, not project status and not an acceptance record, and nothing in it
proves that a requirement passed. Keep it short. When a workstream ends,
move its durable facts into the proper pages and archive long checkpoint
history under `docs/history/archive/`.

### Conventions

- Lowercase, hyphenated file names. Milestone records keep their
  `phase-13x-…` names.
- Relative links between documents. Repository paths in code font.
- One `#` title per file. Stable headings: other pages link to them.
- State the commit or date for any claim about current behaviour that can
  go stale.

## Commits

Do not reset, discard, force-push or overwrite other people's changes. Commit
or push only when the task's Git policy allows it.

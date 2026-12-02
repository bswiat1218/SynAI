---
name: synai-docs-roadmap-sync
description: Synchronize SynAI documentation and roadmap/status pages with actual behaviour and evidence. Use after accepted changes, for documentation audits, and for roadmap or milestone assessments.
---
# Documentation and roadmap synchronization

## Required context

The change or milestone, its evidence (commits, verification entries,
acceptance records), and the rules in `docs/development/contributing.md`.

## Procedure

1. Find the affected pages through `docs/index.md` and the placement table in the contributing guide.
2. Compare each claim with source, tests and evidence. Fix stale or contradictory text; do not duplicate authoritative requirements, link to them.
3. Update `docs/overview/project-status.md` only when a capability materially changes state, and roadmap status only with linkable evidence.
4. Executed test results go in `docs/history/verification/phase-13-verification.md`, newest first. Acceptance changes go only in the authoritative acceptance document.
5. When superseding, keep history: mark superseded or archive under `docs/history/archive/` and add a relocation row to `docs/history/README.md`.
6. Use the status vocabulary in `docs/overview/terminology.md`.
7. Run (or request) `python scripts/check_docs.py` after moves or heading changes.

## Roadmap assessment

For a milestone: list each requirement with its source, the implementation
reference, the test or evidence, a status, and blockers. Separate
engineering completion, offline verification and operational acceptance.
Recommend the next objective with measurable acceptance criteria.

## Escalate when

Evidence is missing for a claimed status, or a change would alter
acceptance criteria or project scope.

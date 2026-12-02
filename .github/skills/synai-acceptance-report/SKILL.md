---
name: synai-acceptance-report
description: Final acceptance assessment and consolidated completion report for a SynAI objective or milestone. Use before declaring any task or milestone complete.
---
# Acceptance and completion report

## Procedure

1. List each acceptance criterion with its evidence: executed command and result, reviewer report, or acceptance record. Anything without evidence is "Not run" or "Blocked", not passed.
2. Have the final change set reviewed: `git status --short --branch` and `git diff --stat`, and confirm that only in-scope files changed and pre-existing user changes are intact.
3. Collect unresolved findings by severity. A Medium-or-higher security finding blocks completion unless fixed and re-reviewed, or explicitly accepted by the owner.
4. For Phase 13 work, acceptance status comes only from `docs/security/phase-13f-a5-acceptance.md` and the milestone records. Offline results are never host or production acceptance.

## Report

- Objective and scope.
- Changes (files) and decisions.
- Verification: commands, counts, reviewer results.
- Unresolved findings, blockers and required approvals.
- Repository state: branch, HEAD, working tree.
- Status, exactly one of: **COMPLETE** (all criteria evidenced), **IMPLEMENTED** (pending manual or external verification), **PARTIALLY COMPLETE**, **BLOCKED**.
- Recommended next action.

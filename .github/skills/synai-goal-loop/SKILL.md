---
name: synai-goal-loop
description: Use for end-to-end SynAI milestone implementation, long autonomous coding sessions, regression repair, test completion, and resuming work after context compaction or a development break. Maintains an evidence-based work queue without creating competing acceptance ledgers.
---
# SynAI goal-driven engineering loop

Use this workflow when the task calls for finishing a milestone, implementing a complex feature across components, or resuming an interrupted coding campaign. A specific user prompt and phase acceptance document define *which* work is authorized.

## 1. Reconstruct (also after compaction)

1. Inspect local branch, HEAD, staged/unstaged/untracked files and recent commits. Preserve all pre-existing work.
2. Read `docs/index.md` (documentation map), `docs/overview/project-status.md`, the applicable architecture documents, the relevant milestone record under `docs/milestones/`, the authoritative acceptance document under `docs/security/`, and `docs/development/agent-run-state.md` if it exists.
3. Inspect actual implementations and test discovery. Treat historical summaries/checkpoints as leads, not verified code or current runtime evidence.
4. If the working tree changed since the checkpoint, reconcile and amend the queue before editing.

## 2. Establish the actionable queue

- For each requirement record: owner document/row, current observed state, dependencies, next smallest action, verification method, approval classification and evidence reference.
- Do not copy the authoritative milestone matrix into the checkpoint: link to it. For Phase 13F-A.5, maintain the original 13 rows only in `docs/security/phase-13f-a5-acceptance.md`.
- Partition tasks into: authorized deterministic work, independent review needed, real-runtime evidence needed, external explicit approval needed, and blocked/unsupported.

## 3. Execute and iterate

**OBSERVE → PRIORITIZE → IMPLEMENT → TEST → REVIEW → REPAIR → REVALIDATE → CONTINUE**

- Choose the highest-priority authorized item with satisfied dependencies.
- Prefer the smallest correct change, with positive/negative/adversarial tests where relevant.
- Execute focused tests and regression commands; record their exact results, skipped cases and limitations.
- Request a separate focused review for changed trust, concurrency, native-memory, filesystem, registry or process-ownership boundaries; investigate and repair verified findings.
- If repeated attempts fail, preserve a minimal reproduction, classify the blocker, and work on the next independent authorized item rather than looping indefinitely.
- When the `SynAI Orchestrator` runs this loop, implementation, testing and review are delegated to the specialist agents, and its goal-loop limits apply (at most three remediation iterations per task, at most three concurrent read-only reviews, one writer per file scope, no recursive delegation). See `.github/agents/orchestrator.agent.md`.

## 4. Durable checkpoint contract

Maintain `docs/development/agent-run-state.md` for a substantial session. Use the [checkpoint template](references/checkpoint-template.md) and keep it compact. Include:

- Scope and authoritative documents; local branch, HEAD, working-tree state and task authorization limits.
- What was changed and how it was verified (exact commands/outcomes); what was skipped and why.
- The active queue and **one next actionable task**; unresolved defects, risks, approvals and environment requirements.
- Checkpoint timestamp and the last known current commit/diff reference; clearly distinguish past evidence from evidence newly executed this run.

The checkpoint is working state, not permanent project documentation: it is not the roadmap, project status or an acceptance record. Put executed test results in the verification record (`docs/history/verification/phase-13-verification.md`), acceptance changes only in the authoritative acceptance document, and material capability changes in `docs/overview/project-status.md`. When a workstream ends, archive long checkpoint history under `docs/history/archive/` and keep the live file short.

Update the checkpoint after a meaningful workstream, before a large context change, and at the end of the session. Do not overwrite pre-existing user notes or use a checkpoint as proof of acceptance. Commit only when Git policy allows. Re-read it after compaction, then independently validate its claims.

## 5. End condition

Continue through all independent authorized work. Do **not** declare the milestone fully complete until each mandatory criterion has real applicable evidence and required independent review. If VM/host/production approval or a test environment is missing, report **PARTIALLY COMPLETE — EXTERNAL ACCEPTANCE BLOCKED** with exact outstanding gates.

Autopilot is a continuation mechanism, not consent or a substitute for independent security/acceptance proof. Never weaken fail-closed checks to achieve a passing status.

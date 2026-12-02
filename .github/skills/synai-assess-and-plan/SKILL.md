---
name: synai-assess-and-plan
description: Repository assessment, architecture assessment and implementation planning for a SynAI development objective. Use at the start of a task to establish current state, affected components, constraints, acceptance criteria and a bounded task plan.
---
# Assess and plan

## Required context

The objective and any owner constraints. Read only as far as the task needs,
in the order given in `.github/copilot-instructions.md`.

## Procedure

1. **Repository state.** `git status --short --branch`, HEAD, recent commits (or ask the Debugger to capture them if you have no terminal). Note uncommitted and untracked work that must be preserved.
2. **Current state.** `docs/overview/project-status.md`, then the relevant milestone record via `docs/milestones/README.md`. Implemented does not mean enabled.
3. **Architecture.** `docs/architecture/system-overview.md`, `docs/architecture/trust-boundaries.md` (normative) and the relevant ADRs and component pages.
4. **Code.** Locate the affected modules and their tests with search. Read callers of changed interfaces.
5. **Classify** the task: small, standard, security-sensitive, debugging, documentation, performance, model evaluation or milestone (see the workflow table in `.github/agents/orchestrator.agent.md`).
6. **Plan.** For each task: objective, owner agent, file scope, acceptance criteria, verification command, approval classification (authorized, needs owner approval, blocked) and dependencies. Keep writers on disjoint file scopes.

## Expected output

Current state (verified facts with references), affected components, risks
and security-sensitive areas, acceptance criteria, the ordered task list and
required approvals.

## Escalate when

The objective conflicts with trust boundaries, an accepted ADR or Phase 13
restrictions; the scope is unclear in a way that changes the design; or an
operation needs approval.

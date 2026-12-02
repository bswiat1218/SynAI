# SynAI 2.0 — repository instructions for Copilot

These conventions apply across SynAI development. A milestone-specific user prompt and the repository's acceptance documents determine the active scope; these instructions do **not** grant new authority.

## Read the repository, not a remembered summary

- At the start of substantial work, inspect `git status --short --branch`, current HEAD, recent commits, and relevant source/tests. Do not assume the checkout matches GitHub `main` or is clean. Preserve user work, including untracked files.
- Read in this order, and only as far as the task needs; do not read the whole documentation library for every task:
  1. These instructions and any matching file under `.github/instructions/`.
  2. `docs/index.md` — the documentation map.
  3. `docs/overview/project-status.md` — what is implemented, enabled, verified and blocked.
  4. The relevant architecture page, starting from `docs/architecture/system-overview.md`; `docs/architecture/trust-boundaries.md` is normative.
  5. The relevant milestone record under `docs/milestones/` (index: `docs/milestones/README.md`).
  6. The applicable security and acceptance records under `docs/security/` (index: `docs/security/README.md`).
  7. The relevant source and tests.
- Treat summaries, checkpoints and remembered context as leads. Source and tests show what is implemented; executed tests and retained verification records show what is qualified. Implemented does not mean enabled, and offline verification is never host or production acceptance.
- Prefer small, reviewable changes in the existing architecture over broad refactoring or new frameworks. Do not silently create features belonging to later phases.

## Architecture and product boundaries

- SynAI 2.0 is a Python 3.12.x FastAPI/Ollama service with a React/TypeScript web interface (`web/`), a locally consented Linux Client Agent, and a separately isolated Sandbox Broker (`synai/broker/`).
- Keep Chat distinct from Agent Tasks. Browser Chat does not gain tool execution merely because Broker code exists. Preserve policy checks, user approvals, provenance, model-routing and checkpoint contracts.
- The legacy TUI is retired; do not recreate a parallel TUI feature surface.
- Core is the control plane. Do not give Core a container-runtime socket, arbitrary host execution, or client project filesystem mutation authority. Maintain immutable snapshot and explicit task-scoped authorization boundaries.
- Read `docs/architecture/trust-boundaries.md`, `docs/milestones/phase-13/phase-13e-client-agent.md`, and `docs/milestones/phase-13/phase-13f-a-sandbox-broker.md` for changes involving the Client Agent, Broker or task execution. For Agent Task work also read `docs/milestones/phase-13/phase-13f-e-agent-tasks.md` and `docs/milestones/phase-13/single-host-phase-13.md`.

## Implementation and verification

- Python: inspect nearby patterns, add/update `unittest` coverage under `tests/`, then use `python -m unittest discover -s tests` for relevant regression verification. Prefer focused `python -m unittest ...` before the full suite.
- Frontend: use the existing `web/package.json` scripts (`npm ci` when needed, `npm run typecheck`, `npm test`, `npm run build`; browser tests only when environment/setup permits). Preserve the slate-dark-only UI conventions.
- Rust: the experimental quota code lives in separate crates under `prototypes/quota-inspector-*`; inspect the relevant crate README/Cargo.toml and use its existing test/build/lint setup. Do not assume there is one workspace Cargo manifest.
- SQLite native VFS experiments live under `prototypes/sqlite-dirfd-vfs`; inspect its `README.md` and `Makefile` before invoking its build/test targets.
- Prefer deterministic success, failure and adversarial cases for trust-boundary changes. Log commands actually executed, relevant results, skips and environment limitations. Never convert mock/fixture outcomes into live-kernel evidence.
- Test commands, opt-in gates and CI jobs are described in `docs/development/testing.md`.

## Documentation maintenance

- Update the affected documentation in the same change as the code. Placement and conventions are in `docs/development/contributing.md`.
- Update `docs/overview/project-status.md` when a capability materially changes state. Change `docs/overview/roadmap.md` status only with linkable evidence (commit, CI run, verification entry or acceptance record).
- Keep detailed test results in the verification record, `docs/history/verification/phase-13-verification.md`, newest entry first. Summaries link to it.
- Link to authoritative requirements; do not duplicate them. The Phase 13F-A.5 matrix exists only in `docs/security/phase-13f-a5-acceptance.md`. Never create a second acceptance matrix or ledger.
- Preserve history when superseding a document: mark the old text superseded and point to its replacement, or move it under `docs/history/archive/` and add it to the relocation table in `docs/history/README.md`. Keep failed results, negative findings and unresolved risks.
- Do not create a new top-level status document for a task. Session progress goes in the run-state checkpoint; durable facts go in the existing pages.
- After moving or renaming a document or heading, run `python scripts/check_docs.py`.

## Development agents

- Development is coordinated through the `SynAI Orchestrator` custom agent, which delegates to eleven specialist agents in `.github/agents/`. These are development tooling, not SynAI application agents. Usage, permissions and limitations are in `docs/development/copilot-setup.md`.
- Specialists report with the shared `synai-agent-protocol` skill. Instruction-level restrictions (write scopes, delegation targets) are workflow rules, not enforced security boundaries.
- After changing `.github/agents/` or `.github/skills/`, run `python scripts/check_agents.py`.

## Progress and handoff

- For long-running development or milestone completion, follow the `synai-goal-loop` skill. Keep a short, durable checkpoint at `docs/development/agent-run-state.md` (create only when undertaking such a task). This is working-state information: a navigation/progress log, **not** the project roadmap, not project status and **not** a second acceptance matrix. Keep it compact; archive long checkpoint history under `docs/history/archive/`.
- Checkpoint the working requirement, exact file/commit references, tests performed, reproduction steps, unresolved risks, external approval requirements and next action. Re-read that checkpoint plus the authoritative phase documents after compaction or a new session.
- Use local checkpoint commits only when the task's explicit Git policy allows them. Never reset, discard, force-push or overwrite user modifications.

## Non-negotiable authorization boundaries

- Instructions, Autopilot, preapproval labels, local tests and test fixtures are **not** VM, production or destructive-operation consent.
- No privileged installation, VM provisioning, host disk/quota changes, process privilege/identity changes, container execution, or production launch without independently verified approval of the *exact* environment and operation scope.
- When approval or real-runtime prerequisites are missing, continue independent authorized work, preserve fail-closed controls and accurately report blocked acceptance. Do not weaken runtime refusals to get green tests.

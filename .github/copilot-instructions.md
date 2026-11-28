# SynAI 2.0 — repository instructions for Copilot

These conventions apply across SynAI development. A milestone-specific user prompt and the repository's acceptance documents determine the active scope; these instructions do **not** grant new authority.

## Read the repository, not a remembered summary

- At the start of substantial work, inspect `git status --short --branch`, current HEAD, recent commits, and relevant source/tests. Do not assume the checkout matches GitHub `main` or is clean. Preserve user work, including untracked files.
- Read `README.md`, relevant files under `docs/architecture/`, and the current milestone's design/acceptance documents before modifying cross-component behavior.
- Prefer small, reviewable changes in the existing architecture over broad refactoring or new frameworks. Do not silently create features belonging to later phases.

## Architecture and product boundaries

- SynAI 2.0 is a Python 3.12.x FastAPI/Ollama service with a React/TypeScript web interface (`web/`), a locally consented Linux Client Agent, and a separately isolated Sandbox Broker (`synai/broker/`).
- Keep Chat distinct from Agent Tasks. Browser Chat does not gain tool execution merely because Broker code exists. Preserve policy checks, user approvals, provenance, model-routing and checkpoint contracts.
- The legacy TUI is retired; do not recreate a parallel TUI feature surface.
- Core is the control plane. Do not give Core a container-runtime socket, arbitrary host execution, or client project filesystem mutation authority. Maintain immutable snapshot and explicit task-scoped authorization boundaries.
- Read `docs/architecture/trust-boundaries.md`, `docs/phase-13e-client-agent.md`, and `docs/phase-13f-a-sandbox-broker.md` for changes involving the Client Agent, Broker or task execution.

## Implementation and verification

- Python: inspect nearby patterns, add/update `unittest` coverage under `tests/`, then use `python -m unittest discover -s tests` for relevant regression verification. Prefer focused `python -m unittest ...` before the full suite.
- Frontend: use the existing `web/package.json` scripts (`npm ci` when needed, `npm run typecheck`, `npm test`, `npm run build`; browser tests only when environment/setup permits). Preserve the slate-dark-only UI conventions.
- Rust: the experimental quota code lives in separate crates under `prototypes/quota-inspector-*`; inspect the relevant crate README/Cargo.toml and use its existing test/build/lint setup. Do not assume there is one workspace Cargo manifest.
- SQLite native VFS experiments live under `prototypes/sqlite-dirfd-vfs`; inspect its `README.md` and `Makefile` before invoking its build/test targets.
- Prefer deterministic success, failure and adversarial cases for trust-boundary changes. Log commands actually executed, relevant results, skips and environment limitations. Never convert mock/fixture outcomes into live-kernel evidence.

## Progress and handoff

- For long-running development or milestone completion, follow the `synai-goal-loop` skill. Keep a short, durable checkpoint at `docs/development/agent-run-state.md` (create only when undertaking such a task). This is a navigation/progress log, **not** a second acceptance matrix.
- Checkpoint the working requirement, exact file/commit references, tests performed, reproduction steps, unresolved risks, external approval requirements and next action. Re-read that checkpoint plus the authoritative phase documents after compaction or a new session.
- Use local checkpoint commits only when the task's explicit Git policy allows them. Never reset, discard, force-push or overwrite user modifications.

## Non-negotiable authorization boundaries

- Instructions, Autopilot, preapproval labels, local tests and test fixtures are **not** VM, production or destructive-operation consent.
- No privileged installation, VM provisioning, host disk/quota changes, process privilege/identity changes, container execution, or production launch without independently verified approval of the *exact* environment and operation scope.
- When approval or real-runtime prerequisites are missing, continue independent authorized work, preserve fail-closed controls and accurately report blocked acceptance. Do not weaken runtime refusals to get green tests.

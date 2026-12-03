# SynAI agent run — checkpoint

> Working state for the goal loop: scope, what this session did and what is
> next. It is **not** project status, the roadmap or an acceptance record, and
> nothing here proves a requirement passed. Authoritative sources:
> [project status](../overview/project-status.md) (summary),
> [A.5 acceptance](../security/phase-13f-a5-acceptance.md) (acceptance),
> [verification record](../history/verification/phase-13-verification.md)
> (evidence). Checkpoint history through 2026-12-01 is archived, unchanged, at
> [`history/archive/agent-run-state-through-2026-12-01.md`](../history/archive/agent-run-state-through-2026-12-01.md).

- Updated (UTC): 2026-12-02T17:50Z
- Goal / phase: development-agent infrastructure remediation ("Permission
  denials" rules). Development tooling only; **not Phase 13 evidence**.
  Engineering phase carried forward: Phase 13F-E offline integration.
- Authoritative requirements: the owner's remediation request;
  [Copilot development agents](copilot-setup.md#verification-status);
  [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md) for the carried-forward work.
- Execution profile / authorization: owner-approved edits to agent, skill and
  development documentation and local tests only. No commit, push or staging,
  install, host change, container execution or production action. No VM
  approval manifest exists.
- Local git: `main` at `d28b347` ("New agents"), equal to `origin/main`;
  `57dc4c3` committed the 2026-12-01 documentation restructuring. Uncommitted,
  unstaged changes: `.github/agents/orchestrator.agent.md`,
  `.github/skills/synai-agent-protocol/SKILL.md`,
  `docs/development/copilot-setup.md`,
  `docs/history/verification/phase-13-verification.md`, and this file.
  `scripts/check_agents.py` and `tests/test_check_agents.py` were changed and
  reverted; they are reported identical to HEAD.

## Verified changes since preceding checkpoint

| Change / commit or diff reference | Tests or review actually executed | Result / evidence |
| --- | --- | --- |
| 2026-12-01 documentation restructuring committed | Commit `57dc4c3` | Committed; CI result not recorded here |
| Development-agent infrastructure | Commit `d28b347` | Committed; see [verification record](../history/verification/phase-13-verification.md#development-agent-infrastructure--2026-12-01) |
| `## Permission denials` in `orchestrator.agent.md` and `synai-agent-protocol/SKILL.md`; `copilot-setup.md` verification status, permissions paragraph and troubleshooting rows; referenced-path check in `check_agents.py` added then withdrawn | `check_agents.py`, `check_docs.py`, checker/link unit tests, full local discovery, three static review iterations | Uncommitted. Commands and results: [Development-agent remediation — 2026-12-02](../history/verification/phase-13-verification.md#development-agent-remediation--2026-12-02) |

## Next executable tasks (ordered, concise)

1. Owner: review and commit the 2026-12-02 change set if accepted. CI has
   not run on it.
2. Owner decision (Low finding; remediation limit of three iterations
   reached): the "add a narrowly scoped approval rule" option in
   `orchestrator.agent.md` lacks limits: only the owner adds the rule; it is
   limited to the exact command and task and removed afterwards; it is never
   used for VM, host, privileged, container, destructive or production
   operations.
3. Phase 13F-E offline acceptance (carried forward): obtain a verifiably
   independent bounded security review of the custody repairs through
   `02c1ffa`; decide on protected reconciliation-history anchoring and
   independent physical supervision. Offline, review-gated.
4. Stream-bound pre-dispatch leaf pinning for mTLS reconciliation. Offline
   engineering, then independent review.
5. Read-only host inventory (P1A first, per the A.5 record). Operator action;
   external approval required.

## Blocked and unverified

- 13F-E offline acceptance: not accepted; needs items 3 and 4.
- Full local Python discovery: default `/tmp` fails the Broker fixture
  ancestry check. QA's final run used a private scratch `TMPDIR` (mode 700,
  under `$HOME/.cache`, created and removed in the same shell call) on the
  final tree, whose Python code is identical to HEAD `d28b347`: Ran 1352,
  failures=2, errors=0, skipped=4 (all opt-in container and Ollama gates).
  Final checks on that tree: `check_agents` 0 problems, `check_docs`
  0 problems, 5 focused tests OK, `git diff --check` clean, 5 modified
  files, no untracked files. Details:
  [Development-agent remediation — 2026-12-02](../history/verification/phase-13-verification.md#development-agent-remediation--2026-12-02).
- `tests/test_broker_registry_owner_vfs.py`: the same 2 failures ("cannot
  load the pinned VFS") occur at `d28b347`, so they are pre-existing in this
  environment. Root cause (pinned VFS not loadable locally) is undiagnosed;
  next step: a Debugger diagnosis or a CI comparison.
- Informational: `path_mentions` in `scripts/check_docs.py` has no `..`
  containment check. Out of scope this session.
- Local native build: C development headers and `sqlite3ext.h` are absent
  here; rely on the `deterministic-native` CI job.
- Every host, runtime and production gate: external approval and live
  evidence required. Production Broker and Agent Task execution are NO-GO.
- Owner decisions reported by the documentation audit: missing `LICENSE` and
  `NOTICE`; tracked `web/node_modules/`; unreferenced `prompts/` and
  `results/`.

## Next action after resuming

Re-read `git status --short --branch` and reconcile it with this checkpoint;
if the owner has committed the 2026-12-02 change set and decided the Low
finding, start task 3 by reading
[13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md) and the newest
entries of the verification record.

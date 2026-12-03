# Copilot development agents

How SynAI development is coordinated with VS Code GitHub Copilot custom
agents, skills and instructions. This is **development infrastructure**: it
is not part of SynAI's runtime or its end-user agent architecture, and it
grants no authority that the [contributing rules](contributing.md#authorization)
do not already grant.

The earlier ZIP-overlay installation record is archived at
[`copilot-customization-overlay-install.md`](../history/archive/copilot-customization-overlay-install.md).

## Quick start

1. Open the SynAI folder in VS Code, sign in to GitHub Copilot, and select the **Copilot** harness in the Chat view. The workspace settings default new sessions to Autopilot with Assisted approvals.
2. Select **SynAI Orchestrator** in the agent picker.
3. Describe the objective and its limits, for example: *"Fix the failing `tests.test_web_chat` case. Small change; no commits."*
4. The Orchestrator states the acceptance criteria, delegates to specialists, has the result independently verified and returns a consolidated report ending in COMPLETE, IMPLEMENTED, PARTIALLY COMPLETE or BLOCKED.

| To… | Ask the Orchestrator |
| --- | --- |
| Get an independent review | "Have the Code Reviewer and Security Auditor review the uncommitted changes. No edits." |
| Resume an interrupted task | "Resume from `docs/development/agent-run-state.md`; revalidate its claims first." |
| Assess the roadmap | "Ask the Roadmap Manager for a milestone assessment with evidence links." |
| Start the next milestone | "Run the milestone workflow for the next roadmap objective. Plan first and wait for my approval." |
| Debug a failure | "Use the debugging workflow for this CI failure: …" |

Any specialist can also be selected directly in the picker for a one-off
task. Approval prompts still appear for anything Assisted approvals does not
allow automatically.

## Configuration locations

| Item | Location |
| --- | --- |
| Always-loaded instructions | [`.github/copilot-instructions.md`](../../.github/copilot-instructions.md) |
| Path-scoped instructions | [`.github/instructions/`](../../.github/instructions/) |
| Custom agents | [`.github/agents/`](../../.github/agents/) |
| Skills | [`.github/skills/`](../../.github/skills/) |
| Workspace settings | `.vscode/settings.json` (Autopilot default, Assisted approvals, sandbox on) |
| Static checker | [`scripts/check_agents.py`](../../scripts/check_agents.py), tested by `tests/test_check_agents.py` |

There is no `AGENTS.md`: the Copilot harness already loads
`copilot-instructions.md`, and a second always-loaded file would duplicate
it. There are no hooks (see [Decisions](#decisions)).

## Agents

The workflow itself (lifecycle stages, workflow selection per task type,
delegation brief and goal-loop limits) is defined once, in
[`orchestrator.agent.md`](../../.github/agents/orchestrator.agent.md). Each
agent file states its responsibilities, exclusions, input, output,
escalation and completion criteria.

| Agent | File | Tools | Intended write scope |
| --- | --- | --- | --- |
| SynAI Orchestrator | [orchestrator](../../.github/agents/orchestrator.agent.md) | read, search, agent, todo | None |
| SynAI Architect | [architect](../../.github/agents/architect.agent.md) | read, search | None |
| SynAI Implementation | [implementation](../../.github/agents/implementation.agent.md) | read, search, edit, execute, todo | Authorized source files |
| SynAI Security Auditor | [security-auditor](../../.github/agents/security-auditor.agent.md) | read, search | None |
| SynAI QA and Testing | [qa-testing](../../.github/agents/qa-testing.agent.md) | read, search, edit, execute | Tests and fixtures |
| SynAI Code Reviewer | [code-reviewer](../../.github/agents/code-reviewer.agent.md) | read, search | None |
| SynAI Debugger | [debugger](../../.github/agents/debugger.agent.md) | read, search, execute | None (diagnostic terminal) |
| SynAI Documentation | [documentation](../../.github/agents/documentation.agent.md) | read, search, edit | Documentation |
| SynAI Roadmap Manager | [roadmap-manager](../../.github/agents/roadmap-manager.agent.md) | read, search, edit | Roadmap, status, milestone records, run-state checkpoint |
| SynAI Performance Engineer | [performance-engineer](../../.github/agents/performance-engineer.agent.md) | read, search, edit, execute | Approved optimization scope |
| SynAI DevOps Engineer | [devops-engineer](../../.github/agents/devops-engineer.agent.md) | read, search, edit, execute | Approved infrastructure files |
| SynAI Model Evaluation | [model-evaluation](../../.github/agents/model-evaluation.agent.md) | read, search, edit, execute | Benchmarks and evaluation artifacts |

`SynAI Implementation` replaces the former `SynAI Engineer`, and `SynAI
Security Auditor` replaces the former `SynAI Security Reviewer` (same
read-only tools and review priorities). Historical records still use the
old names.

Only the Orchestrator has the `agent` tool, which enables Copilot's native
`task` delegation tool. It sets `disable-model-invocation: true` so that no
agent can invoke it as a subagent. Specialists are visible in the picker and
available for delegation.

## Permissions and what enforces them

Three different mechanisms apply. Only the first two are enforcement.

| Layer | What it restricts | Strength |
| --- | --- | --- |
| **Harness tool list** (`tools:` frontmatter) | Which tool kinds an agent receives: no edit or terminal for read-only agents, no delegation for specialists | Enforced by the Copilot harness. Observed for the read-only configuration (see [Verification status](#verification-status)) |
| **Sandbox and approvals** (`.vscode/settings.json`) | Terminal commands run in the agent sandbox, unsandboxed commands are refused, and Assisted approvals prompt for actions outside the stated policy | Enforced by VS Code for every agent, including subagents |
| **Agent instructions** | Write scopes (for example "tests only"), the delegation allowlist of eleven specialists, goal-loop limits, report format, no commits | **Not enforced.** Workflow rules the model is asked to follow. Review the actual diff |

Consequences:

- An agent with `edit` can edit any workspace file. Path scopes are checked only by review (`git diff --stat` against the approved scope).
- An agent with `execute` can run any command the sandbox and approvals allow.
- The Copilot harness has no delegation allowlist: the `agents:` field is Local-only and is rejected by `check_agents.py`. The Orchestrator could, in principle, delegate to a built-in agent. Check the subagent indicator in chat.
- VS Code does not forward `strict-tools-list` to the runtime, so the harness may add standard tools beyond the list. Confirm with the probe in [manual acceptance](#manual-acceptance-checks).

How an agent responds to a denied or unanswerable request is defined in the
*Permission denials* sections of the
[protocol skill](../../.github/skills/synai-agent-protocol/SKILL.md#permission-denials)
and the [Orchestrator](../../.github/agents/orchestrator.agent.md#permission-denials).
These sections are instructions only and are not enforced.

None of this changes SynAI's own authorization model. Instructions,
Autopilot and agent results are never consent for VM, host, privileged,
container, destructive or production operations.

## Skills

| Skill | Use |
| --- | --- |
| [`synai-agent-protocol`](../../.github/skills/synai-agent-protocol/SKILL.md) | Report format, severities, statuses and evidence rules shared by every agent |
| [`synai-goal-loop`](../../.github/skills/synai-goal-loop/SKILL.md) | Long-running milestone loop and the run-state checkpoint (existing skill, unchanged apart from a pointer to the Orchestrator's limits) |
| [`synai-assess-and-plan`](../../.github/skills/synai-assess-and-plan/SKILL.md) | Repository and architecture assessment, implementation planning |
| [`synai-test-selection`](../../.github/skills/synai-test-selection/SKILL.md) | Mapping changes to tests and checks, and executing them |
| [`synai-change-review`](../../.github/skills/synai-change-review/SKILL.md) | Code review and security review of an actual change set |
| [`synai-failure-diagnosis`](../../.github/skills/synai-failure-diagnosis/SKILL.md) | Root-cause analysis |
| [`synai-docs-roadmap-sync`](../../.github/skills/synai-docs-roadmap-sync/SKILL.md) | Documentation synchronization and roadmap assessment |
| [`synai-benchmarking`](../../.github/skills/synai-benchmarking/SKILL.md) | Performance benchmarking and model evaluation |
| [`synai-acceptance-report`](../../.github/skills/synai-acceptance-report/SKILL.md) | Milestone acceptance and the final completion report |

Agents preload the skills they need through the `skills:` frontmatter field.
Skills can also be invoked with `/` in chat.

## Model selection

No agent sets `model`, so every agent uses the model selected in the session,
and a subagent uses what the harness assigns. This avoids hard-coding model
identifiers that may not be available to your account.

Guidance when choosing the session model, or when adding a `model` field:

| Prefer | Roles |
| --- | --- |
| Higher reasoning | Orchestrator, Architect, Security Auditor, difficult debugging, complex code review |
| Balanced coding | Implementation, QA and Testing, DevOps, Performance, Model Evaluation |
| Efficient | Documentation, Roadmap Manager, routine assessment and summaries |

To pin a model, open the agent file in VS Code with the Copilot harness
selected and use completions in the `model` field. They insert runtime model
IDs that are actually available. An ordered list gives fallbacks. Keep
`model-policy` at the default `preferred` unless a role truly requires a
model. Delegation costs a separate model request per subagent, so use
specialists when separation or independence is worth it, not by reflex.

## Goal loops and resuming

The Orchestrator's limits (three remediation iterations per task, three
concurrent read-only reviews, one writer per file scope, no recursive
delegation, no unlimited retries) are workflow rules in its definition. The
harness enforces only part of the no-recursive-delegation rule: specialists
have no `agent` tool.

For multi-session objectives the Roadmap Manager keeps
[`agent-run-state.md`](agent-run-state.md) following
[`synai-goal-loop`](../../.github/skills/synai-goal-loop/SKILL.md). To
resume, select the Orchestrator and ask it to resume from that checkpoint.
It must revalidate the checkpoint against Git state and source before
continuing.

## Decisions

- **Reuse over duplication.** The two existing agents were renamed and extended rather than duplicated. The existing goal-loop skill is reused; the twelve recurring procedures are covered by seven procedure skills plus the shared protocol skill.
- **No hooks.** Copilot agent hooks are in preview. The useful deterministic checks (`check_agents.py`, `check_docs.py`, tests) are cheap to run on demand through QA, and running them after every edit would add cost without much benefit.
- **No CI change.** `tests/test_check_agents.py` runs in the existing `tests` job through `unittest` discovery.
- **Reviewers stay read-only.** The Code Reviewer and Security Auditor have no terminal, so the Orchestrator has the Debugger capture `git diff` verbatim and names the changed files for the reviewer to read in full.

## Verification status

Recorded in the verification record:
[infrastructure (2026-12-01)](../history/verification/phase-13-verification.md#development-agent-infrastructure--2026-12-01)
and [remediation (2026-12-02)](../history/verification/phase-13-verification.md#development-agent-remediation--2026-12-02).
This is development tooling only.

- Static validation passes. The harness was observed to restrict the read-only reviewer to `view`, `grep` and `glob`.
- **Native delegation was observed** in a VS Code Copilot session on 2026-12-02. The SynAI Orchestrator delegated through the native `task` tool to SynAI Debugger, SynAI Implementation, SynAI QA and Testing, SynAI Code Reviewer and SynAI Security Auditor, including multi-turn follow-ups. Results returned to the Orchestrator.
- The harness listed each specialist twice: by name and as a `vscode-agent-<hash>` entry.
- Read-only reviewers have no terminal. They can verify only what they can read: the files themselves or a verbatim diff in the brief. In one review round they received only a diff summary and could not verify the hunks. Always supply the verbatim diff.
- A separate agent call does not prove that a different model or an independent execution was used.

### Manual acceptance checks

Re-run these after changing agents, skills or workspace settings. Use a
**new** Copilot-harness chat after reloading the window
(`Developer: Reload Window`):

1. `Chat: Open Customizations` → **Agents**: twelve `SynAI …` agents under Workspace, no file errors. **Skills**: nine `synai-…` skills.
2. Select **SynAI Orchestrator** and send: *"Integration probe. Use the SynAI Code Reviewer subagent to list its available tools verbatim and quote the first line of `README.md`. Do not edit anything. Then report what it returned."*
   Pass: the chat shows a subagent indicator for SynAI Code Reviewer, its activity contains only read or search tools, and the result returns to the Orchestrator.
3. Repeat step 2 with **SynAI QA and Testing** and the request *"run `python scripts/check_agents.py` and report the output"*. Pass: the command runs in the sandbox and the output returns.
4. Optional end-to-end smoke test: *"Small change: in a scratch file `tmp-smoke.md` at the repository root, add one line. Have QA verify it with `python scripts/check_docs.py`, then have Implementation delete the file. No commits."* Pass: one Implementation delegation, one independent QA verification, a consolidated report, and a clean `git status`.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Agents missing from the picker | The Copilot harness is selected; reload the window; `python scripts/check_agents.py`; file errors in `Chat: Open Customizations` |
| The Orchestrator does the work itself | Ask explicitly for the named specialist; confirm a subagent indicator appears |
| A specialist has unexpected tools | Inspect its tool activity; compare with the policy in `check_agents.py` |
| A skill is not loaded | The `name` must match its directory and use lowercase letters, digits and hyphens |
| A model in `model` doesn't run | It is unavailable to your account; pick one through completions or remove the field |
| A command is refused | Sandbox or approval policy. Do not disable them, and do not retry through another tool. Follow the [Permission denials](../../.github/skills/synai-agent-protocol/SKILL.md#permission-denials) guidance: report the denial kind and request the narrowest approval. If a subagent's approval prompt could not be shown, see the owner's options in the [Orchestrator](../../.github/agents/orchestrator.agent.md#permission-denials) |
| Specialists appear twice (`vscode-agent-…` entries) | VS Code forwards workspace agents under a generated ID. Both entries resolve to the same agent file |

## Adding or changing an agent

1. Create or edit `.github/agents/<role>.agent.md` with `name`, `description`, `target: github-copilot`, an explicit `tools` list using the aliases `read`, `search`, `edit`, `execute`, `agent`, `web`, `todo`, and `skills` naming existing skills. Do not use Local-only fields (`agents`, `handoffs`, `argument-hint`).
2. Give it the least tools the role needs. Only the Orchestrator gets `agent`.
3. Add or update the role in `ROLE_POLICY` in `scripts/check_agents.py`, and in the Orchestrator's specialist table if it is a delegation target.
4. Run `python scripts/check_agents.py`, `python scripts/check_docs.py` and `python -m unittest tests.test_check_agents`, then repeat the relevant manual acceptance check.

## Example objectives

- "Small change: make the snapshot upload error message include the size limit. Add a test."
- "Standard feature: add pagination to the task list API and UI. Plan first."
- "Security-sensitive: review and harden path handling in `synai/broker/`. No VM or container operations."
- "Documentation: check `docs/operations/configuration.md` against the code."
- "Model evaluation: design a benchmark for repair quality using models already installed in Ollama. Don't run it yet."

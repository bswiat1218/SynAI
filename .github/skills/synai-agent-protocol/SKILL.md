---
name: synai-agent-protocol
description: Shared report format, severity scale, status vocabulary and evidence rules for SynAI development agents. Load whenever a SynAI specialist returns results to the SynAI Orchestrator or a reviewer reports findings.
---
# SynAI development-agent protocol

Applies to the development agents in `.github/agents/`. It is development
infrastructure, not SynAI application behaviour. The workflow it supports is
described in `docs/development/copilot-setup.md`.

## Report format

Return one concise report. Omit a field only when it is "None".

```
Agent:
Assigned objective:
Status:                 # task status below
Scope examined:         # files, commits, commands, documents actually inspected
Findings:               # severity, file:line, evidence, impact, recommendation
Changes made:
Files affected:
Verification performed: # exact commands and verification status
Evidence:               # outputs, counts, file:line references
Risks:
Unresolved issues:
Required approvals:
Recommended next action:
```

Label every statement as **Verified** (observed this run, with evidence),
**Assumption**, **Recommendation** or **Unverified claim** whenever the
distinction is not obvious.

## Vocabulary

- Finding severity: Critical, High, Medium, Low, Informational.
- Task status: Not started, In progress, Completed, Partially completed, Failed, Blocked, Not applicable.
- Verification status: Passed, Failed, Not run, Blocked, Not applicable.

For product capability status, use the project vocabulary in
`docs/overview/terminology.md` instead. Never write "done", "works" or
"ready" for something that is implemented but not enabled, or verified only
offline.

## Evidence rules

1. Inspect the actual repository state. Do not rely on another agent's summary.
2. A command result counts only if it was executed in this run. Quote the command and its outcome.
3. Fixture, mock and offline results are never live-kernel, VM, host or production evidence.
4. A separate agent call is not proof of an independent model or independent execution.
5. Never weaken an assertion, refusal, approval gate or acceptance criterion to obtain a passing status.
6. Report blocked work and missing authorization explicitly. Do not work around a denied action.
7. Stay within the delegated scope. Report out-of-scope problems; do not fix them.

## Permission denials

- Report a denied operation exactly: the command or path, the denial text, and its kind: a sandbox or OS denial, a declined approval, or an approval prompt that could not be shown. "Could not request permission" in a non-interactive subagent means no one could answer; it is neither a sandbox denial nor consent.
- Treat an approval prompt that could not be shown as a denial: mark the operation Blocked and do not proceed.
- Do not retry the denied operation through another tool, interpreter or utility, and do not circumvent it.
- Continue the in-scope work that the denial does not affect. Mark only the affected checks Blocked.
- Approval granted to the Orchestrator or in an earlier session is not inherited. A delegation brief can narrow authority but cannot create it. An owner approval applies to a specialist only when the brief quotes it with the exact operation and scope. For VM, host, privileged, container, destructive and production operations, that quote is necessary but not sufficient: the operation still needs the harness approval prompt or the independently verified owner approval required by `docs/development/contributing.md`. Otherwise report it Blocked.
- Running existing tests that call `chmod` or `fchmod` on paths they create inside their own temporary directory is allowed when the brief authorizes that test run. This allowance covers only the tests' own calls. An agent never runs `chmod`, `fchmod` or `chown` itself on a fixture, on an ancestor of the temporary directory, or on any repository, shared runtime, host or system path. It never does so to satisfy Broker ownership or permission checks or to get past a denial. This does not override `.github/instructions/python-tests.instructions.md`.

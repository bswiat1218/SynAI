# Phase 13 consolidated verification — 2026-11-28

**PARTIALLY COMPLETE — EXTERNAL ACCEPTANCE BLOCKED.**
Engineering and real-runtime verification gaps also remain; this is not a
claim that all offline implementation is finished. The latest CI addendum
below supersedes earlier current-source native build blockers, but not any
host or production acceptance gate.

## Single-host decision record and Package A and 0 design review at `d510af6` — 2026-12-03

**Offline CI evidence, owner decisions and static design review only. Not
host, VM or production evidence.** No A.5 matrix row changed. No production
source changed and no host commands were run in this documentation pass.
Phase 13F-E offline acceptance: **NOT ACCEPTED**. Production Broker and Agent
Task execution: **NO-GO**.

**Baseline.** `refs/heads/main` = `d510af6d60b38007a6de219abb5c9cbe1847865b`,
whose parent is `8aa8e1d`; commit message "Single-host qualification
readiness: F1 custody fix, inventory, plan". This commits the working-tree
change set recorded as uncommitted in the `8aa8e1d` entry below (the F1
worker-custody fix, the inventory script and its guard test, and the
documentation). The statements in that entry that this change set "has not
been run in CI" are superseded by the run below.

**CI (observed from the Actions job logs by the DevOps specialist in this
session, not executed locally).** GitHub Actions
[run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411),
head SHA `d510af6`, push to `main`, attempt 1, 2026-12-03T06:01:51Z to
06:07:25Z, conclusion success; the only run for that SHA. Previous baseline:
`8aa8e1d`, run 47034633714 (entry below).

| Job | Job ID | Conclusion | Observed detail |
| --- | --- | --- | --- |
| `tests` | 144048916608 | success | `Ran 1364 tests in 306.487s`, `OK (skipped=31)` |
| `frontend` | 144048916261 | success | vitest 68 passed; typecheck clean; vite build OK |
| `deterministic-native` | 144048916659 | success | Not read beyond the conclusion |
| `toolcache-trust-diagnostic` | 144048916555 | success | Diagnostic only |

The per-test breakdown of the 31 skips was not recorded for this run. A skip
is not a pass.

**Owner decisions (2026-12-03), in the owner's words.**

- "The single-host, single-operator, single-task completion path is adopted
  as the product development target."
- "ADR 0008's bounded tmpfs workspace is approved as the engineering
  direction, conditional on feasibility, completion of its mandatory
  conditions, independent security review and host qualification. This is
  not final ADR security acceptance or production authorization."
- "Prefer a dedicated fixed-size filesystem for bounding Broker-side storage
  if the inventory and reviewed design establish that it satisfies the
  necessary isolation, capacity, inode and accounting requirements. Do not
  provision it yet."
- Deferred: Podman runtime probes, host modifications, LXD operations and
  unrelated repository maintenance.

Product direction is adopted. The engineering design is selected
conditionally. Security properties are **not** accepted: there is no
independent review and no host qualification. Recorded in
[ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03).

**Campaign 1.** No operator evidence has been supplied in the checkout, and
none has been reviewed. Status: awaiting operator evidence; not reviewed; no
host capability is confirmed. The script sha256 is reported unchanged at
`bd9b0ce88061f5f72a459b8788af9348ecb78d7bf32c8b2e732bb1e345c62ebb`; QA
recomputed it with `sha256sum scripts/single_host_inventory.sh` on
2026-12-03 before commit `8fcee64`, and the value matched. Checklist and
known blind spots:
[Campaign 1 status](../../milestones/phase-13/single-host-qualification.md#campaign-1-status).

**Design reviews (static; no tests executed by reviewers).**

| Review | Subject | Result |
| --- | --- | --- |
| SynAI Architect | Package A: stream-bound mTLS leaf pinning | Design: asyncio streams + `start_tls` + h11, one pinned connection per exchange |
| SynAI Architect | ADR 0008, Package 0 and storage | Design: UID exclusion map, quiescence and export sequence, frame protocol, registry states, dedicated-filesystem recommendation |
| SynAI Security Auditor | Package A design | Acceptable as implementation basis with required changes. 0 Critical, 0 High, 2 Medium, 5 Low, 5 Informational |
| SynAI Security Auditor | Package 0 design | Acceptable as implementation basis with required changes. 0 Critical, 0 High, 7 Medium, 7 Low, 4 Informational |

The required changes are integrated into
[ADR 0008's revised conditions](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#mandatory-conditions)
and the designs of record for
[Package A](../../milestones/phase-13/single-host-qualification.md#package-a-implementation-ready-scope-design-of-record)
and
[Package 0](../../milestones/phase-13/single-host-qualification.md#package-0-implementation-ready-scope-design-of-record);
the earlier ADR conditions are kept there, marked superseded. Every reviewer
reported as "Claude by Anthropic", with the version not verifiable. A
separate agent call is not an independent-model review, so the
independent-review gate stays **open**.

**Later review rounds (static).**

- *Round 2:* a SynAI Security Auditor re-reviewed the revised ADR 0008 and
  `single-host-qualification.md` against source. All 21 round-1 Medium and
  Low findings were resolved (Package A F1–F7; Package 0 M1–M7 and L1–L7).
  There was no new finding at Medium or above. It raised 3 Low items (the
  import readback identity, the kill-target cgroup wording, the
  lifecycle-state literals) and 2 Informational items (cite
  `synai/broker/app.py:1704-1711`; a `terminated` artifact is not released
  unless the task is `completed`). Verdict: the design documents are
  acceptable as the implementation basis for offline implementation.
- *Round 3 (final remediation iteration under the three-iteration limit):*
  the Documentation agent applied all five items to ADR 0008 conditions 3,
  4, 6, 9 and 12 and to the Package 0 design of record. Round 3 was **not**
  re-reviewed.

Every reviewer again reported itself as "Claude by Anthropic", with the
version not verifiable, so these rounds are neither independent-model
review nor security acceptance.

Post-commit: QA verified `check_docs.py` 81 files 0 problems;
`tests.test_docs_links` and `tests.test_single_host_inventory` 10 tests OK;
`git diff --check` clean; no changes under docs/security, .github, synai,
tests, scripts or web. Committed locally as `8fcee64` (not pushed). Code
Reviewer: no Medium-or-higher; Low wording items addressed in a follow-up
docs commit.

**Phase 13F-E classification** (unchanged apart from the CI commit):
implemented; offline CI verified at `d510af6` (run 47046935411); not
independently security reviewed; not host qualified; not production
accepted.

## CI at `8aa8e1d`, F1 custody fix and single-host planning — 2026-12-03

**Offline evidence and static review only. Not host, VM or production
evidence.** No A.5 matrix row changed. Phase 13F-E offline acceptance:
**NOT ACCEPTED**. Production Broker and Agent Task execution: **NO-GO**.

**Baseline.** Local `HEAD` and `origin/main` are both
`8aa8e1d6e35addbf0e9f405c773cca96b4e6710e`. `02c1ffa` is an ancestor. The
commits after it (`57dc4c3` documentation restructure, `d28b347` agents,
`8aa8e1d` agent fixes) change only `docs/`, `.github/`, `scripts/` and
`tests/`; no `synai/` source changed after `02c1ffa`.

**CI (observed through the Actions API, not executed locally).** GitHub
Actions [run 47034633714](https://github.com/bswiat1218/SynAI/actions/runs/47034633714),
workflow "Test source checkout", head SHA `8aa8e1d…`, push to `main`,
attempt 1, created 2026-12-03T04:21:24Z. Previous baseline: `02c1ffa`,
run 46603698148 (entry below).

| Job | Job ID | Conclusion | Observed detail |
| --- | --- | --- | --- |
| `toolcache-trust-diagnostic` | 144007638443 | success | Diagnostic only |
| `tests` | 144007638738 | success | `$RUNNER_TEMP/synai-tests/bin/python -m unittest discover -s tests -v`: `Ran 1352 tests in 303.143s`, `OK (skipped=31)`, no `FAIL` or `ERROR` lines |
| `frontend` | 144007638797 | success | Not read beyond the conclusion |
| `deterministic-native` | 144007638913 | success | Log contents not checked beyond the success status |

The 31 skips: 25 `RustUnixCompatibilityTests` (cargo fixture harness), 1
`GoldenProtocolTests` native, 1 `dirfd_vfs.so` not built, 1 `test_agent`
container opt-in, 1 `test_web_container_isolation`
(`SYNAI_RUN_CONTAINER_TESTS`), 1 `test_web_container_memory_identity`
(`SYNAI_TEST_CONTAINER_IMAGE`), 1 Ollama smoke. A skip is not a pass.

This run covers commit `8aa8e1d` only. The F1 fix, the inventory script and
its test, and the documentation below form a working-tree change set on top
of `8aa8e1d` and have **not** been run in CI.

**F1 fix (working tree on top of `8aa8e1d`).** The bounded core review (below)
demonstrated that task B could be stranded because task A's retained worker
custody was attributed to it: `SnapshotWorker.run` raised
`worker_cleanup_unresolved` for any caller, and the prepare/execute handlers
in `synai/web/task_lifecycle.py` then marked B unresolved. `SnapshotWorker.run`
(`synai/intelligence/worker.py`) now raises `worker_cleanup_unresolved` only
when the retained custody task ID equals the caller's; otherwise it raises
`worker_custody_held`, and B fails before admission as
`failed/context_worker_failed`. The check runs before the lease, intent record,
authority check and launch. Tests added to `RealWorkerTests` in
`tests/test_production_tasks.py`:

- `test_previous_task_unresolved_custody_is_not_attributed_to_a_later_task`,
  shown to fail on the unmodified source;
- `test_retained_custody_guard_refuses_before_lease_intent_or_launch`;
- `test_retained_custody_fails_later_reserved_execution_before_admission`;
- `test_retained_custody_returns_held_error_to_admitted_task_intelligence_tool`,
  added after the re-review Low below. It calls `runner._invoke` directly in
  the admitted state, because under retained custody the full route cannot
  reach admission (pre-admission context fails first). It asserts that the
  tool output is `{"error": "worker_worker_custody_held"}`; that `_launch`,
  `_lease` and `_record` are not called; that `_unresolved` stays the same
  object, still bound to A; that B's state and `failure_code` are unchanged
  (not uncertain, not `worker_cleanup_unresolved`); and that there are no new
  Broker requests and B's owner remains live.

| Command | Result |
| --- | --- |
| `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -v tests.test_production_tasks.RealWorkerTests`, before the admitted-path test | Ran 7, OK (three repeated runs) |
| Same interpreter, `tests.test_production_tasks tests.test_web_production_tasks tests.test_index_worker`, before the admitted-path test | Ran 169, OK |
| **Final:** `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -v tests.test_production_tasks.RealWorkerTests` | Ran 8 tests in 8.350s, OK |
| **Final:** `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest tests.test_production_tasks tests.test_web_production_tasks tests.test_index_worker` | Ran 170 tests in 138.570s, OK |
| `git diff --check` (final) | Clean |
| `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -v tests.test_single_host_inventory` (guard test for the new inventory script; first version) | 4 tests, OK |
| `sh -n` syntax check of `scripts/single_host_inventory.sh` under dash, `bash --posix` and busybox `sh` (first version) | Passed |
| `shellcheck` | Not run (not installed) |
| `sha256sum scripts/single_host_inventory.sh` (QA; first version) | `59a38f3f576d092544b2f1bcc25cab3c4b2b74bce4fcb7d4cc0d5522a5b14405`. **Superseded before commit** by the revision below; this version was never committed |
| QA, after the documentation edits: `python scripts/check_docs.py` | 81 files, 0 problems |
| QA: `tests.test_docs_links` and `tests.test_single_host_inventory` (first script version) | 6 OK |
| QA: focused suites `tests.test_production_tasks tests.test_web_production_tasks tests.test_index_worker` | 170 OK |
| Inventory script revision after Code Reviewer Lows: `curl -q` (ignores `~/.curlrc`); a 10 s `timeout` per probe; runs without the completion marker must not be retained; the guard test is now an allowlist | — |
| Same guard-test command, second version | 7 tests, OK |
| `sh -n` under dash, `bash --posix` and busybox `sh`, second version | Passed |
| `shellcheck`, second version | Not run (not installed) |
| sha256 of the second version | `4e01a2faf6577762e128232f20249849ed015d292539e30f76db7312315f3303`. **Superseded before commit** by the final revision below; this version was never committed |
| Final inventory script revision after the Code Reviewer re-review: `--no-pager` on `systemctl`; `timeout -k 2 10`; the guard test pins the exact 142-command list, refuses backticks anywhere and restricts assignments and `export` | — |
| Same guard-test command, final version | 8 tests, OK |
| `sh -n` under dash, `bash --posix` and busybox `sh`, final version | Passed |
| sha256 of the final version | `bd9b0ce88061f5f72a459b8788af9348ecb78d7bf32c8b2e732bb1e345c62ebb`; applies to the version committed with this change |

These are fixture results only.

**Bounded core review (2026-12-03, static, reviewers executed no tests).**

| ID | Classification | Severity | Disposition |
| --- | --- | --- | --- |
| F1 | Demonstrated implementation defect: misattributed retained custody | Medium | Fixed in the working tree; see above |
| F1 residual | The innocent task B becomes terminally failed; no UI-specific text for this case | Low | Open |
| F2 | Fail-closed availability limitation: `_recover` blocks the event loop in `process.wait` (2 s per task) | Low | Open |
| F3 | Out-of-scope enhancement: `validate_queued_execution(required=False)` | Informational | Not addressed |

Every other area reviewed was fail-closed, including: an expired lease is not
treated as termination proof, and pidfd observation is not treated as
independent supervision.

**F1 security re-review.** Iteration 1 found nothing Medium or above.
Iteration 3 (static; Security Auditor reported as an Anthropic Claude model,
version not verifiable) found no Critical, High or Medium findings and
judged F1 fixed. Verified by reasoning, not by execution: the guard cannot
release, lose or misattribute task A's custody; nothing can launch while
custody is retained; `custody` is built server-side, so a caller cannot use
it to escape marking; matching on task ID only fails closed; and the tests
distinguish the guard from the flock lease. Remaining:

- Low, closed: on the admitted-task intelligence-tool path,
  `worker_custody_held` is now returned to the model as a tool error rather
  than marking B uncertain. Covered by
  `test_retained_custody_returns_held_error_to_admitted_task_intelligence_tool`
  (final results above: 8 and 170 OK, fixture only).
- Informational: `_tick` cancellation is checked before the guard (label
  only).
- Informational, pre-existing, out of scope: same-task re-entry at
  generation+2 may not settle through `recover_task_custody`; this fails
  closed and `close()` handles it.

**Bounded Broker review (2026-12-03, static).** No demonstrated defects.

| Item | Classification | Severity |
| --- | --- | --- |
| 1.2 Owner IPC not activated | Missing OS-enforced trust boundary | Medium |
| 5.2 Same-UID registry replacement | Missing OS-enforced trust boundary (already documented) | High |
| 2.1 inspect→stop/rm TOCTOU for a same-UID Podman user | Missing OS-enforced trust boundary | Medium |
| 2.3 Supervision flock does not cover `setsid` or fd-closing descendants | Host qualification requirement | Medium |
| 3.1 Whole-history deletion undetectable without an anchor | Missing OS-enforced boundary / anchor | Medium |
| 3.2 Evidence is not Broker-signed | Missing OS-enforced boundary / anchor | Medium |
| Real mTLS reconciliation transport is refused: httpx exposes no pre-write hook for the peer certificate, and a `/health` probe and the POST can use different connections | Demonstrated design gap, guarded by refusal (package A) | — |
| Peer-requested `running→completed` has no negative test | Missing test evidence | Low |
| `idle_timeout` is `None`; peer-supplied quarantined container ID; probe docstring overstates what it proves; `ConnectError` after `sent=True` | Low findings | Low |
| `core_client` TLS 1.2, no identity encoding, no CRL; servers do not pin the client identity | Out of scope | — |

**Runtime design review.** The Architect recommended one rootless container
per task with a bounded tmpfs `/workspace`; the Security Auditor answered
**AGREE WITH CONDITIONS** (10 mandatory conditions). Recorded as the
proposed, not accepted,
[ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md).
Latent create-policy findings in the currently refused path
(`create_arguments`, `synai/broker/runtime.py:260-283`), not patched and folded into package 0:
`--userns keep-id:uid=65532` with `--user 65532` runs task code as the Broker
host UID (**High, latent**); no `--memory-swap`; `--ipc private` gives an
unbounded `/dev/shm` and `/dev/mqueue`; the `sleep infinity` init runs as the
task UID; the ordinary `submit` path is unpinned. The resulting engineering
packages and qualification campaigns are in the
[single-host qualification plan](../../milestones/phase-13/single-host-qualification.md).

**Reviewer-model caveat.** All reviews in this entry are bounded static
reviews by agents of the same model family (reported as "Claude by
Anthropic"; version not verifiable). Separate agent calls do not establish an
independent model or independent execution. The independent security review
gate is **unresolved**.

**Not run.** Full local discovery: Broker fixture tests fail locally with
"Filesystem ancestor is untrusted" because `/tmp` is `nobody:nogroup` 1777.
This is environmental; CI covers those tests at `8aa8e1d`. The ancestry check
was not relaxed. The inventory script was not run on the host. No Podman,
container, host or VM operation was performed.

## Development-agent remediation — 2026-12-02

**Development tooling only. Not Phase 13 evidence.** This entry records
changes to the VS Code Copilot development-agent instructions. It also records
the first observed native delegation; see
[Copilot development agents](../../development/copilot-setup.md#verification-status).
No application, runtime, security, CI or acceptance file changed, and no
Phase 13F-A.5 row changed. Nothing here is host, VM or production acceptance.

Baseline: branch `main` at `d28b347` ("New agents"), equal to `origin/main`,
with an uncommitted working tree. Nothing was committed, pushed or staged.

**Delegation observed.** In a VS Code Copilot session, the SynAI Orchestrator
delegated through the native `task` tool to the following specialists:

- SynAI Debugger, for Git state capture, with a multi-turn follow-up.
- SynAI Implementation, for three remediation iterations.
- SynAI QA and Testing.
- SynAI Code Reviewer and SynAI Security Auditor. Each re-reviewed later
  iterations through multi-turn follow-ups.

Results returned to the Orchestrator. The harness listed each specialist
twice: by name and as a `vscode-agent-<hash>` entry.

**Limitations.**

- The read-only reviewers have no terminal and relied on the verbatim diff in
  the brief. In iteration 1 they received only a diff summary and could not
  verify the hunks. Later rounds included the verbatim diff.
- A separate agent call does not prove that a different model or an
  independent execution was used.

**Change set.** A `## Permission denials` section was added to
`.github/skills/synai-agent-protocol/SKILL.md` and
`.github/agents/orchestrator.agent.md`. The sections cover the following:

- Reporting a denial exactly, including its kind: a sandbox or OS denial, a
  declined approval, or an approval prompt that could not be shown. A prompt
  that could not be shown is treated as a denial, not as consent.
- No retrying or working around a denial, and continuing the work it does
  not affect.
- Approvals are not inherited. A brief can narrow authority but cannot
  create it. For an owner approval to apply, the brief must quote it. For VM,
  host, privileged, container, destructive and production operations, that
  quote is necessary but not sufficient.
- Only a test's own `chmod` or `fchmod` inside its own temporary directory is
  allowed. Agents never run `chmod` or `chown` themselves, and the rule defers
  to `.github/instructions/python-tests.instructions.md`.
- A sandbox-policy change is a separate owner-approved operation.
- The options available to the owner when a prompt cannot be shown.

**Withdrawn.** Iteration 1 added a referenced-path check to
`scripts/check_agents.py`. Iteration 2 reverted it to HEAD for two reasons:

- `scripts/check_docs.py` already checks code-font paths in `README.md` and
  `.github` through `path_mentions`.
- The new check had defects in fence handling (it failed open), symlink
  handling and its regex.

`scripts/check_agents.py` and `tests/test_check_agents.py` are identical to
HEAD.

**Reviews.**

- Security Auditor, iteration 1: one Medium finding, a re-delegation loophole
  created by the word "unchanged", and several Low findings. All were
  resolved or moot in iteration 2.
- Code Reviewer, iteration 2: one Medium finding. The `chmod` bullet
  conflicted with "never change permissions" in
  `python-tests.instructions.md`. It was resolved in iteration 3.
- Final re-review, iteration 3 (Security Auditor and Code Reviewer, static
  reading only, no commands run): all earlier findings are resolved or moot,
  and no Medium or higher finding is open. The three-iteration limit was
  reached, so the open items below were reported to the owner:
  - Low (both reviewers): the "Permission denials" section of
    `orchestrator.agent.md` offers the owner "add a narrowly scoped approval
    rule". It does not say that only the owner adds such a rule, that the
    rule is limited to the exact command and task and removed afterwards, or
    that it is never suggested for VM, host, privileged, container,
    destructive or production operations. Agents are not explicitly barred
    from editing approval rules.
  - Informational (out of scope): `path_mentions` in `scripts/check_docs.py`
    has no `..` containment check.

| Check | Command | Result |
| --- | --- | --- |
| Full discovery (iteration 1 code, before the revert; Python 3.12.11) | `TMPDIR="$HOME/.cache/synai-qa-tmp" python3 -B -m unittest discover -s tests` | Ran 1353 in 675 s; failures=2, errors=0, skipped=4 |
| Static agent/skill validation (after iteration 3) | `python3 scripts/check_agents.py` | 12 agents and 9 skills; 0 problems |
| Documentation links (after iteration 3) | `python3 scripts/check_docs.py` | 79 files; 0 problems |
| Checker and link tests (after iteration 3) | `python3 -B -m unittest tests.test_check_agents tests.test_docs_links -v` | 5 tests OK |
| **Final QA, final tree:** Python unchanged from HEAD | `git diff --quiet HEAD -- scripts/ tests/ synai/ web/ prototypes/ .vscode/` | Exit 0 |
| Final QA: full discovery (Python 3.12.11) | Same private-`TMPDIR` pattern; `python3 -B -m unittest discover -s tests` | Ran 1352 in 671 s; failures=2, errors=0, skipped=4 |
| Final QA: whitespace | `git diff --check` | Clean |
| Final QA: static agent/skill validation | `python3 scripts/check_agents.py` | 12 agents and 9 skills; 0 problems |
| Final QA: documentation links | `python3 scripts/check_docs.py` | 79 files; 0 problems |
| Final QA: checker and link tests | `python3 -B -m unittest tests.test_check_agents tests.test_docs_links -v` | 5 tests OK |
| Final QA: working tree | `git status --short --branch`; `git status --untracked-files=all` | Exactly 5 modified files; no untracked files |

Notes on the full discovery runs:

- Each run used a private scratch `TMPDIR` outside the checkout. For the
  final run, the scratch directory was created and removed in the same shell
  call. These were the first full local discovery runs to get past the
  `/tmp` ancestry problem, and no permission denial occurred.
- The earlier count of 1353 included a checker test that was later reverted.
- Both runs had the same two failures, both in
  `tests/test_broker_registry_owner_vfs.py`:
  - `PinnedVfsFailClosedTests.test_unloadable_extension_with_matching_digest_poisons_the_process`
    failed with `AssertionError: None is not true` (line 261).
  - `PinnedVfsProcessTests.test_owner_registry_through_pinned_vfs_in_child_process`
    failed with `AssertionError: 5 != 0` (line 196). The child process
    reported `BrokerError: Process SQLite engine cannot load the pinned VFS.`
    on stderr, raised at `synai/broker/registry_vfs.py:103`.
- The Python code in the final tree is identical to HEAD, so these failures
  already existed at `d28b347` in this environment. The cause, that the
  native VFS cannot be loaded locally, is still an **assumption** and has not
  been diagnosed. CI has not run on this change set.
- All four skips are opt-in tests:
  - `test_agent` `ContainerIntegrationTests`: needs the disposable-container
    opt-in.
  - `test_web_container_isolation`: needs `SYNAI_RUN_CONTAINER_TESTS`.
  - `test_web_container_memory_identity`: needs `SYNAI_TEST_CONTAINER_IMAGE`.
  - `test_web_ollama_smoke`: needs `SYNAI_RUN_OLLAMA_SMOKE`.
- Process note: QA briefly started a malformed command that wrote a log to
  `$HOME/.cache`, outside the checkout. It was stopped, the log was removed,
  and its output was not used.

## Development-agent infrastructure — 2026-12-01

**Development tooling only — not Phase 13 evidence.** This entry records the
VS Code Copilot development-agent configuration described in
[Copilot development agents](../../development/copilot-setup.md). It changes no
application, runtime, security, CI or acceptance file. No Phase 13F-A.5 row
changed, and nothing here is host, VM or production acceptance.

Baseline: branch `main`, HEAD `57dc4c3`, uncommitted working tree. Interpreter
`.venv-3.12-ubuntu/bin/python` (3.12.3) unless noted.

| Check | Command | Result |
| --- | --- | --- |
| Static agent/skill validation | `python3 scripts/check_agents.py` | 12 agents and 9 skills checked; 0 problems |
| YAML cross-check | `yaml.safe_load` of all 21 agent/skill headers | All parse as mappings |
| Checker tests | `python -B -m unittest tests.test_check_agents -v` | 3 tests OK (includes fixture violations and unquoted-YAML rejection) |
| Documentation links | `python3 scripts/check_docs.py`; `python -B -m unittest tests.test_docs_links tests.test_check_agents` | 79 Markdown files, 0 problems; 5 tests OK |

**Runtime observations (real, not simulated).**

- Before the rename, the former `SynAI Security Reviewer` agent
  (`tools: ['read', 'search']`) was invoked through the native Copilot `task`
  tool. It reported only `view`, `grep` and `glob`. This shows the harness
  applies the tool aliases for that configuration.
- After the rename, the session's cached agent type `synai-security-reviewer`
  failed with `Failed to load prompt … No such file or directory`, so agent
  definitions are resolved from disk per invocation. The session's VS Code
  forwarded copy of the same reviewer again reported only `view`, `grep` and
  `glob`, and read the new `security-auditor.agent.md` header.

**Pending manual acceptance.** Agent discovery of the twelve renamed or new
agents and real Orchestrator→specialist delegation could not be exercised in
this session. The session's agent list is fixed at start. The manual checks
are listed in the guide's *Manual acceptance checks* section.

The Orchestrator's restriction to the eleven specialists is instruction-only.
The Copilot harness has no delegation allowlist.

## CI observation at `02c1ffa` and documentation restructuring — 2026-12-01

**CI (observed, not executed locally).** The fixture-remediation commit
`02c1ffa3d08c3bbf42b32226369fdd2a2dbce513` is `main` and matches
`origin/main`. GitHub Actions
[run 46603698148](https://github.com/bswiat1218/SynAI/actions/runs/46603698148)
for that SHA was read through the Actions API during a documentation audit:

| Job | Conclusion | Observed detail |
| --- | --- | --- |
| `tests` | success | Log tail: `Ran 1347 tests in 298.437s` / `OK (skipped=31)` |
| `deterministic-native` | success | Every step succeeded, including "Test protected-owner compatibility prerequisites", which failed at `59f0c47`, and the analyzer and sanitizer steps that had not run then |
| `frontend` | success | Typecheck, Test and Build steps succeeded |
| `toolcache-trust-diagnostic` | success | Diagnostic only |

Not read: native and frontend test counts, and the composition of the 31
skips (an earlier run with the same count recorded 26 Rust/native-harness,
4 opt-in container/Ollama and 1 unbuilt-VFS skip). No log is retained in the
repository. In short: CI was observed green at `02c1ffa`, which is the
"trusted full CI rerun" requested in the entry below, for that commit only.
It is hosted-runner offline evidence, read by an agent and not independently
re-checked. The change set described next has **not** been run in CI.

**Unchanged decisions.** Phase 13F-E offline acceptance: **NOT ACCEPTED**.
A verifiably independent review, protected reconciliation-history anchoring,
independent physical supervision and stream-bound mTLS pinning remain open.
Production Broker and Agent Task execution: **NO-GO**. No A.5 matrix row
changed.

**Documentation restructuring (this entry's change set).** Documentation was
reorganized by purpose; this record moved from `docs/development/` to
`docs/history/verification/`. Clickable links in this record were retargeted.
Earlier entries are otherwise unchanged, and their plain-text path mentions
keep the locations of the time; see the
[relocation table](../README.md#relocated-documents). No production source,
workflow, readiness control or acceptance requirement was changed. The change
set is not documentation-only: one read-only tool and one test were added,
`scripts/check_docs.py` and `tests/test_docs_links.py`.

**Executed validation (this session, Python 3.12.3, working tree on top of
`02c1ffa`, uncommitted).**

| Command | Result |
| --- | --- |
| `.venv-3.12-ubuntu/bin/python -B scripts/check_docs.py` before any move | 44 Markdown files, 207 internal links, 0 problems (baseline) |
| Same command after the restructuring | 60 Markdown files, 520 internal links (96 with heading anchors) and 51 code-font path mentions in `README.md` and `.github/`; **0 problems** |
| `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q tests.test_docs_links tests.test_web_openapi tests.test_web_foundation` | **17 passed** |
| `git diff --check` and `git diff --cached --check` | Clean |
| Search for the former document paths outside the relocation table | None remaining |
| `git status --short -- synai web .github/workflows pyproject.toml` | No changes |

The link check found three broken links immediately after the automated
retargeting (link text in code font was skipped); they were corrected and the
check rerun. Moved historical files were compared with `HEAD` after
normalizing link targets: this record and the archived checkpoint differ only
by link targets, the archive banner and this entry.

A read-only SynAI Security Reviewer pass over the new and changed pages
reported one high and six medium wording findings, among them that
`synai-broker` cannot start without provisioned storage, that only one of
three readiness reasons is unconditional, and that the single-host path is a
proposed target. Each was checked against source and the pages were
corrected. The reviewer ran no tests, could not diff against `HEAD`, and its
model independence is not established; this is not an independent acceptance
review.

**Not run:** full Python discovery (the default `/tmp` fails the Broker
fixtures' ancestry check, as recorded below), the native job, the frontend
scripts and Playwright (no frontend or shared contract changed). Mermaid
diagrams were not rendered. CI has not run on this change set.

## Phase 13F-E CI fixture remediation — 2026-12-01

The [source test log](https://github.com/bswiat1218/SynAI/actions/runs/46600344748/job/142479704477)
at `59f0c47dc31c4d120bff320d8d973e0d2b587405` reports **1,346 run,
1 failure, 2 errors, 31 skipped**. The [native job](https://github.com/bswiat1218/SynAI/actions/runs/46600344748/job/142479704593)
passed the Rust checks and the SQLite VFS suites (20 and 8 tests), then failed
4 of 7 owner feasibility tests with `claim_invalid`. Both logs were checked
against [run 46314002396](https://github.com/bswiat1218/SynAI/actions/runs/46314002396)
at `1fd830f`: the same failures, with 1,344 Python tests in the earlier run.
Frontend typecheck, Vitest, build and the toolcache diagnostic passed in both
runs. There were no additional reported failures at `59f0c47`; native steps
after the failed owner step did not run.

All seven failures were **fixture defects**, not evidence of broken production
guards. Only tests and these records changed:

| Fixture | Correction and refusal checked |
| --- | --- |
| [Native owner semantics](../../../prototypes/sqlite-dirfd-vfs/test_owner.py) (4 errors) | Issue signed 120-second claims on the same controlled wall clock used inside the transaction. An expired claim with a stale caller time leaves the slot free and writes no operation. The history fixture now completes the running removal and releases its slot in the same transaction, using its operation ID and deadline. Original assertions for opaque results, oversized evidence and 513 sequential allocations are retained. |
| [Snapshot finalization](../../../tests/test_broker.py) | Forward the cancellation argument through the real recursive immutability routine. Expire the monotonic clock at the deadline **after the snapshot root** is immutable; assert `snapshot_deadline`, mode `0500`, and no published workspace. |
| [Reconciliation](../../../tests/test_broker_reconciliation.py) | Exercise trust loss during both inspect and remove on independent allocations. An inconclusive inspection fences the subsequent removal even after trust returns: no second absence probe, runtime mutation or release. |
| [Owner restart](../../../tests/test_broker_registry_owner.py) | `release_pending` is a pre-restart state, not permission to resume cleanup. After restart the original allocation is quarantined, ordinary slot access is refused, custody is unresolved and the pending-release queue is empty. |

**Local evidence (Python 3.12.3, SQLite 3.46.1).** On the baseline the native
owner class reproduced the four CI errors at the post-lock time check. After
the fixture changes its five focused cases passed. Full owner discovery using
the existing local VFS extension passed **8/8**:

```sh
.venv-3.12-ubuntu/bin/python -B -m unittest discover \
  -s prototypes/sqlite-dirfd-vfs -p test_owner.py -v
PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q \
  tests.test_broker_reconciliation.BrokerReconciliationDeadlineIsolationTests \
  tests.test_broker_prepare_workers.BrokerLeaseFenceIsolationTests \
  tests.test_broker_registry_owner.RegistryOwnerProxyCompatibilityTests \
  tests.test_broker_registry_owner.RegistryOwnerUntrustedEvidenceTests \
  tests.test_production_tasks tests.test_task_reconciliation tests.test_broker_transport
```

The second command passed **267/267**. An earlier run including
`tests.test_broker.BrokerProtocolTests` had 269 passes and one
`filesystem_ownership_invalid` setup error. The four targeted filesystem-backed
cases (snapshot finalization, inspect/follow-up removal, independent removal,
owner restart) also stopped at that ancestry check, before their assertions.
`TMPDIR` was unset and `/tmp` was `nobody:nogroup`, mode `1777`. **This is
not the cause of the GitHub failures.** No scratch redirection or ancestry
override was used to make these cases pass.

The local native job could not be replicated in full. With installed Rust
1.99.0, the fixture and protocol crates passed debug/release tests and builds,
fmt and Clippy. The ABI crate passed 25 unit tests but its header-layout check
lacked C development headers; the native crate had 54 passes and four
`InventoryAuthorityUnavailable` failures in temporary inventory fixtures.
`make -C prototypes/sqlite-dirfd-vfs -B PYTHON=/home/luser/synai/.venv-3.12-ubuntu/bin/python test`
and GCC `-fanalyzer` stopped at missing `sqlite3ext.h`. No rebuilt or sanitized
VFS is claimed. The existing native/Python golden refusal test passed. The
CI-pinned SQLite version is 3.45.1. Frontend was not rerun locally because
its code and shared contracts are unchanged.

**Decision:** ready for an operator push and trusted full CI rerun, **not**
a green-run or offline acceptance claim. Production Broker and Agent Task
execution remain **NO-GO**. No workflow, production source, host configuration
or deployment readiness changed; no Podman execution.

## Phase 13F-E final custody repairs and regression — 2026-12-01

**Offline acceptance: NOT ACCEPTED. Production execution: NO-GO.**
The remediation is committed through `1fd830fde26aba8f6086df55e4d89124db36f903`;
the final regression additions and this evidence update follow that checkpoint
without amending it. No push, host change, Podman, production dispatch, client
patch or readiness bypass was performed.

The latest static-review findings produced these additional deterministic
repairs, beyond the recovery, session/operator authorization, bounded history
validation and frontend CI changes described below:

- A free slot is not release proof for an unfinished task. Removal must
  update exactly one matching task/allocation/owner slot row or roll back.
  An already released slot cannot be released again by a new removal request;
  read-only inspection remains available subject to custody checks.
- Inconclusive inspection retains its durable request and slot-domain fence,
  including when a runtime child cannot be proven reaped. Runtime trust is
  rechecked when settling inspection, not redundantly after a removal release.
- Recovery of a removed container requires its exact full 64-hex identity,
  matching allocation/image/snapshot/profile and trusted runtime evidence
  both before and after the absence probe. Positive and negative cases pass.
- Normal cleanup and reconciliation recheck their current registry custody
  before further runtime stop/kill/removal and individual workspace removals.
  Completion also checks custody and lease before termination and before its
  completed transition. Its cleanup-authority helper is defined before use;
  the former branch-local definition could raise `UnboundLocalError`.
  Registry-backed tests show revocation blocks the next file removal and
  prevents completion after termination. The non-activated owner IPC's
  read-only custody checks do not authorize peer assertions of physical
  completion or slot release.

**Limits, not repaired claims.** Checks between mutations cannot recall an
already-started syscall and are not independently bounded physical supervision.
Watchdog/recovery custody, crash-surviving process ownership and exclusive
Broker-instance supervision still need a separately reviewed design and
qualification. Recovery conservatively quarantines even legitimate reuse of
an old task's slot; removing this availability restriction requires reviewed
allocation-scoped provenance or exclusive custody, not another permissive
condition. Lost release responses and legacy unresolved custody may strand
tasks. Complete reconciliation-history deletion still requires a protected
anchor/storage assumption to detect; canonical JSON validation does not supply
that anchor. Real mTLS reconciliation remains disabled pending stream-bound
pre-dispatch leaf pinning.

**Executed evidence.** Python **3.12.3**, SQLite **3.46.1**:

| Scope | Result |
| --- | --- |
| Combined task/API, worker, reconciliation, transport and owner command below | **343 passed** before the final two test-only additions |
| Affected Broker/owner/transport command below, including those additions | **110 passed** |
| Explicit 20 child/worker lifetime selectors below | **20 passed** |
| Web/Chat/OpenAPI command below | **252 passed on rerun** |
| Node **22.22.1** frontend typecheck, Vitest, production build and schema check | **68 passed**, all commands succeeded |

The generated OpenAPI also matched the current Python schemas byte-for-byte:
`.venv-3.12-ubuntu/bin/python -B -m synai.web.openapi | cmp - web/openapi.json`.

Counts overlap and are not full discovery. The first 252-test run failed
`SnapshotJournalTests.test_expiry_waits_for_in_flight_publication` with
`expired`/`available` observer ordering reversed. Its source is unchanged
from `f3e6bb8`; it passed alone and the entire batch then passed. This is
recorded as an intermittent existing test, not concealed by a code change.
Expected injected transport-close and chat-persistence errors were logged.
One worker invocation used the nonexistent `tests.test_broker_child_processes`
selector and failed import; the existing 20 explicit lifetime selectors were
then used successfully. One added fixture initially lacked two task columns;
the complete 110-test batch passed after correcting the fixture.

Full current-diff discovery and deterministic-native CI are **not verified**.
`TMPDIR` is unset; a fresh read-only observation found `/tmp` owned by
`nobody:nogroup`, mode `1777`, which the unchanged filesystem-ancestry
predicate rejects. No repeated full-discovery attempt, trust relaxation or
scratch relocation inside the checkout was used. Full local verification
needs explicit approval of a private scratch directory outside the checkout
with verified ancestry; alternatively run the committed diff in trusted CI.
The new frontend Actions job has not run on GitHub for this diff.

The retained reviewer ID returned `No agent found`. A fresh bounded, static
SynAI Security Reviewer pass of commit `026fe117ec3a3fd4233fc52436816e0a1ee863bf`
then reported **no high-confidence findings** in reconciliation settlement,
exact release, removed-container verification, cleanup/completion custody
checks or the read-only owner RPCs. It executed no tests and identified
itself only as Claude by Anthropic, without an exact version; it explicitly
was **not** independent of other runs using that model family. It noted
fail-closed limitations: a discarded post-cleanup inspector result, request
records that can strand a freed slot after an inconclusive inspection or
post-commit evidence failure, and missing negative tests for owner-RPC
round trips and mid-operation authorization revocation. These are recorded
review gaps, not offline acceptance. Earlier
SynAI Security Reviewer reports supplied neither model identity nor verifiable
independent-model status and executed no tests. The reproduced findings and
repairs are recorded above; these tests do not close the fresh-review gate.

**Next gates.** Obtain trusted full Python/native/frontend CI for the committed
diff, obtain a fresh bounded review, and resolve or explicitly accept the
documented protected-storage and supervision dependencies before offline
acceptance. The minimum host-qualification prerequisite remains recovery
and review of the original P1A command set, followed only by separately
authorized exact-host read-only inventory; see the
[A.5 ledger](../../security/phase-13f-a5-acceptance.md). That prerequisite does
not authorize a real disposable coding task.

## Phase 13F-E slot-domain custody follow-up — 2026-11-29

**Offline acceptance: NO-GO. Production execution: NO-GO.** A bounded
security-review follow-up found that a pending inspection could be superseded,
a legacy pending slot release could lose its custody fence when quarantined,
and old-container verification could overlap reuse of the same slot. The
three races were reproduced in deterministic SQLite/async fixtures and fixed
without treating an expired lease or missing process handle as termination.
Pending inspection and removal now exclude each other; legacy pending release
quarantine atomically records uncertainty; and admission and reconciliation
check the entire historical slot-custody domain. Reassignment before recovery
verification quarantines the current allocation and records uncertainty for
both tasks. Missing or inconsistent slot ownership is refused.

The focused tests also cover cancelled inspection, all pending-release
quarantine paths, rollback after an injected quarantine failure, schema
recovery, and successful reuse only after verified inspection completes.
They use controlled dependencies and do not establish crash-surviving kernel
supervision, independent physical termination or live runtime evidence.
Unresolved inspection, cleanup or legacy custody can hold a slot indefinitely.

On Python 3.12.3, the combined task/API, worker, reconciliation, transport
and owner command below passed **334 tests** before the final inconsistent-slot
guard. The affected Broker/owner/transport command passed **100 tests** after
that guard; the separate child/worker command passed **20 tests**. The
web/Chat/OpenAPI command passed **252 tests**. Expected injected close and chat
persistence failures were logged by their tests. On Node 22.22.1, frontend
typecheck, **68 tests**, production build and generated TypeScript schema
check passed. These test batches overlap; their counts are not a full-suite
total.

The final focused reviewer follow-up is pending. The reviewer has not supplied
a model identity or evidence of independent-model execution. Full current-diff
Python discovery and deterministic-native CI remain unverified: the only
available scratch root is `/tmp`, whose mode 1777 and ownership are rejected
by the unchanged Broker ancestry predicate. An explicitly approved private
scratch directory outside the checkout with trusted ancestry, or a trusted
CI run of the committed diff, is required. The frontend Actions job has not
run on GitHub for this diff. No host configuration, Podman, production dispatch,
client patch or readiness bypass was used.

## Phase 13F-E custody and deadline barriers — 2026-11-29

**Offline acceptance: NO-GO. Production execution: NO-GO.** A subsequent
static review identified owner-peer completion and clock forgery, deadline
windows in reconciliation and staging, and overlapping task operations. Its
model identity and independent-model status were unavailable. A fresh narrow
SynAI Security Reviewer then identified six concrete concerns: concurrent
removal custody, post-lock deadline/lease expiry, containment racing start,
monitor containment misclassified as pre-effect, fabricated owner container
identity, and a pre-start termination/result-contract mismatch. That review
executed no tests and could not verify independent-model status. Reproductions
and repairs use controlled mocks and SQLite fixtures, not a live runtime:

A bounded follow-up found two further cross-instance races: normal slot release
could overlap reconciliation or restart cleanup, and watchdog/recovery stops
were not represented in shared worker custody. Fixture reproductions led to
the following additional fail-closed changes:

- Normal cleanup retains its running operation until root removal finishes;
  operation completion and slot release are one registry transaction, which
  also refuses pending reconciliation. A separately reproduced publication
  ordering gap is closed by recording cleanup results in Core only after
  physical release. Restart quarantines pending releases
  rather than repeating physical cleanup. Cancelled or inconclusive removal
  retains its existing durable reconciliation reservation.
- Watchdog and recovery reserve a containment operation in the existing Broker
  ledger before runtime inspection or stop. Other instances cannot reconcile
  while it is running; failed or cancelled containment remains uncertain.
  Without durable quarantine or exclusive custody, containment is refused.
  Completed internal containment rows remain in the Broker ledger but are not
  misrepresented as Core-issued claims in reconciliation evidence.
  This sacrifices automatic emergency action until a separate independent
  supervisor is implemented and qualified.

- The non-activated owner IPC refuses peer assertions of successful or
  pre-effect worker completion, terminal task/container state, and
  readiness with unresolved work, container reservation/binding, a running
  transition, or reconciliation evidence settlement. It uses its own clock
  for claim, nonce and reconciliation authority. These refusals retain slots
  until independently protected physical custody exists.
- Shared-registry admission and dispatch transactions refuse another ordinary
  operation while a task has a claimed, running or uncertain operation.
  The local task lock also spans result publication and durable outcome.
  Cancellation/termination defers both containment and cleanup while another
  worker is unresolved: a concurrent start could otherwise undo a stop. A
  monitor-initiated stop is recorded as an effect and remains uncertain.
  Separate tests reproduced overlap and cleanup before these fences;
  concurrent registry objects also exercised actual SQLite writer serialization
  using a disposable test database.
- A pending removal prevents another instance's inspection or removal from
  superseding its fence. A successful release settles the request; an
  inconclusive or cancelled removal keeps durable custody pending, including
  across restart. A pre-cleanup refusal consumes its request identity without
  fabricating evidence. This may strand a slot until separately supervised
  custody is established.
- Reconciliation rechecks deadlines after lock acquisition, before commit,
  before runtime stop/kill/removal, and before individual workspace removals.
  Dispatch rechecks claim expiry after the operation's registry transaction,
  before either ordinary execution or cancellation side effects. Cancellation
  and removal also revalidate the live lease and deadline after blocking reads
  and immediately before runtime and workspace mutations.
  Snapshot staging checks its precise claim deadline and cancellation between
  mutations and partial metadata writes. These cooperative checks do not
  terminate a blocked syscall or independently prove physical custody.
- A terminate request with no container refuses before deleting the workspace.
  The adapter accepts the existing exact pre-start cancellation result shape.
- A controlled owner/VFS fixture now expects restart to preserve uncertainty.
  It has not been run on this diff because the sandbox's default temporary
  ancestry fails the unchanged Broker trust predicate; no bypass was used.

Python 3.12.3, SQLite 3.46.1: the combined task/API, worker, reconciliation,
transport and owner batch passed **323 tests** before the latest slot-release
deadline and recovery guards; the affected Broker/owner/transport batch passed
**91 tests** afterward. Twenty separately selected authority-worker and
child-lifetime tests also passed, including a test-owned child timeout and reap.
One expected transport-close failure was logged by its test. The complete
affected batch is rerunning after the last guards. Exact commands:

```sh
PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q \
  tests.test_production_tasks tests.test_web_production_tasks \
  tests.test_task_reconciliation tests.test_broker_transport \
  tests.test_index_worker \
  tests.test_broker_prepare_workers.BrokerLeaseFenceIsolationTests \
  tests.test_broker_reconciliation.BrokerReconciliationDeadlineIsolationTests \
  tests.test_broker_registry_owner.RegistryOwnerUntrustedEvidenceTests \
  tests.test_broker_registry_owner.RegistryOwnerProxyCompatibilityTests
PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q \
  tests.test_broker_reconciliation.BrokerReconciliationDeadlineIsolationTests \
  tests.test_broker_prepare_workers.BrokerLeaseFenceIsolationTests \
  tests.test_broker_registry_owner.RegistryOwnerProxyCompatibilityTests \
  tests.test_broker_registry_owner.RegistryOwnerUntrustedEvidenceTests \
  tests.test_broker_transport
PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q \
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation \
  tests.test_web_chat tests.test_planner tests.test_coding_agent_reviewer \
  tests.test_web_coordination tests.test_web_snapshot_journal tests.test_broker_authority
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build
web/node_modules/.bin/openapi-typescript web/openapi.json -o web/src/api/schema.d.ts --check
```

The separate 20-test child/worker command used these exact selectors:

```sh
PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q \
  tests.test_broker_authority_lifetimes.WorkerLifetimeTests.test_repeat_cancellation_joins_worker \
  tests.test_broker_authority_lifetimes.WorkerLifetimeTests.test_direct_worker_task_cancellation_cannot_cancel_underlying_executor_future \
  tests.test_broker_authority_lifetimes.WorkerLifetimeTests.test_worker_exception_during_cancelled_shutdown_is_owned \
  tests.test_broker_authority_lifetimes.WorkerLifetimeTests.test_serialized_workers_never_overlap \
  tests.test_broker_authority_lifetimes.WorkerLifetimeTests.test_blocked_worker_reports_uncertainty_and_event_loop_remains_responsive \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_normal_exit \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_eof_before_exit_still_obeys_whole_deadline \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_blocked_stdout_and_stderr \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_output_exhaustion \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_stream_cancellation_does_not_abandon_child \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_output_failure_at_timeout_is_not_authoritative \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_unreaped_child_is_not_success \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_termination_failure_is_unresolved \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_cleanup_refuses_unowned_process_handle \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_same_pid_different_process_instance_is_not_owned \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_restarted_supervisor_cannot_claim_or_finalize_unknown_child \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_real_child_timeout_is_killed_and_reaped \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_repeated_cancellation_during_cleanup_keeps_child_owned \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_spawn_timeout_retains_late_child_ownership \
  tests.test_broker_authority_lifetimes.ProcessDeadlineTests.test_cancelled_spawn_does_not_guess_pid
```

Node 22.22.1: frontend typecheck, **68 Vitest tests**, build and generated
TypeScript schema check passed. The related web/Chat/OpenAPI batch passed
**252 tests** before the latest narrow-review repairs. A bounded follow-up
review of cleanup custody is in progress. Trusted full current-diff discovery, native CI,
protected history-deletion anchoring, independent restart custody and
verifiably independent-model review remain outstanding. The new frontend CI
job has not yet run on GitHub; the baseline Actions run is not evidence for
this diff. No host configuration, Podman or production execution was used.

## Phase 13F-E custody and admission follow-up — 2026-11-29

**Offline acceptance: NO-GO. Production execution: NO-GO.** A separate
static review raised cross-instance custody, fabricated owner-IPC cleanup
evidence, execution-event ordering and reapproval, prepare failure, and
owner-proxy compatibility concerns. Its model identity and independent-model
status were unavailable. Its follow-up returned a content-policy error without
review results; it is not acceptance evidence.

Deterministic reproductions led to these repairs:

- The non-activated owner proxy refuses both normal slot release and
  reconciliation finish until independently protected physical-custody proof
  exists. An authenticated peer's cleanup string alone is not proof.
- A second Broker instance cannot inspect, clean or release an allocation
  with an `uncertain` operation. The registry independently refuses release.
  The cross-instance test uses an in-memory registry and a controlled live
  asyncio worker; it is not kernel or process-custody evidence. The test
  Broker double now follows the same refusal.
- A rejected `prepare` is uncertain because Broker allocation can precede
  the rejection. Core keeps its execution slot even if the operation was
  recorded as a pre-effect failure. Known pre-dispatch unavailability remains
  separately handled.
- Broker claim expiry is rechecked after the registry write lock and again
  before committing the operation. Tests advance the clock at each boundary
  and verify that no operation is recorded.
- Execution reservation and dispatch events must belong to the same task,
  be version-valid and occur in the correct order. Reapproval and stale or
  legacy reservations cannot cause recovery or admission. The workbench
  displays a blocked reservation rather than offering an unsafe retry.

These are fail-closed repairs, not proof of exclusive crash-safe Broker-instance
ownership, independently retained child supervision, or termination after
restart. Core's held slot can require operator intervention. Trusted full
current-diff discovery, current-diff deterministic-native CI and verifiably
independent security acceptance remain outstanding.

The first current-diff 279-test Python batch found two transport tests still
expecting a released slot after a rejected `prepare`; those assertions were
updated to require uncertainty and slot retention. The five focused
post-dispatch rejection and pre-dispatch unavailability cases then passed.
An earlier 68-test reconciliation run exposed two stale fixture
expectations after the Broker double was made fail-closed; a subsequent
77-test run exposed one inspection-code expectation, also corrected.

## Phase 13F-E final offline regression — 2026-11-29

**Offline acceptance: NO-GO. Production execution: NO-GO.** The current
changes still lack full trusted-environment discovery, current-diff
deterministic-native CI and verifiably independent-model review. A new
frontend CI job is added in the proposed diff but has not run on GitHub;
Actions run 46285167290 applies to the earlier baseline only.

The browser's execution intent is now reserved in the existing task event
ledger before dispatch. The authenticated request must match the exact
displayed task version, and the reservation pins the approval ID, plan
digest and authority digest. Dispatch and admission recheck that binding.
The UI never dispatches after its component unmounts while waiting for the
reservation; a visible reservation disables replay after refresh. Legacy
queued execution commands lacking a reservation are not recovered or
admitted, and cannot be retroactively reserved; cancellation remains subject
to custody proof. All task mutations also reject a stale session-binding
header before controller activation. Command-record reads use a 4-KiB SQLite
limit and canonical, duplicate-key-refusing JSON validation.

Focused failing-then-passing tests reproduced stale session binding, delayed
responses across reload, competing keys, reapproval before and after queued
execution, retroactive reservation of a legacy command, and malformed or
oversized reservation records. The existing session-generation creation
recovery, task-scoped operator access, worker-custody fences, bounded full
history scans, Broker start/staging barriers and default execution refusal
remain in place. Real mTLS reconciliation remains disabled before dispatch
until leaf pinning on the actual stream is independently verified.

Python 3.12.3: the task/API/reconciliation/transport/worker and isolated
Broker batch passed **264 tests** before the final displayed-version and
bounded-command changes. The authority/API suites passed **130 tests** after
those changes and before the final legacy-replay refusal; the complete API
suite passed **44 tests** after that refusal. The related
web/OpenAPI/Chat/planner/snapshot/authority batch passed **252 tests**.
Its first run had one unchanged snapshot-publication ordering failure under
concurrent load; that test passed in isolation and the full batch passed when
rerun without competing suites. `npm --prefix web run typecheck`,
`npm --prefix web test` (**67 tests**), `npm --prefix web run build`, and
`web/node_modules/.bin/openapi-typescript web/openapi.json -o
web/src/api/schema.d.ts --check` passed. No full trusted current-diff
discovery, live Broker, host qualification or production execution was
performed.

Exact Python commands, with `PYTHONPATH=tests`:

- `.venv-3.12-ubuntu/bin/python -B -m unittest -q
  tests.test_production_tasks tests.test_web_production_tasks
  tests.test_task_reconciliation tests.test_broker_transport
  tests.test_index_worker
  tests.test_broker_prepare_workers.BrokerLeaseFenceIsolationTests
  tests.test_broker_reconciliation.BrokerReconciliationDeadlineIsolationTests`
- `.venv-3.12-ubuntu/bin/python -B -m unittest -q
  tests.test_production_tasks tests.test_web_production_tasks`
- `.venv-3.12-ubuntu/bin/python -B -m unittest -q
  tests.test_web_production_tasks`
- `.venv-3.12-ubuntu/bin/python -B -m unittest -q
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
  tests.test_web_chat tests.test_planner tests.test_coding_agent_reviewer
  tests.test_web_coordination tests.test_web_snapshot_journal
  tests.test_broker_authority`

The remaining fail-closed dependencies are independent worker supervision
and restart custody, exact-allocation cleanup, cross-login operator recovery,
a protected history anchor against wholesale deletion, and pre-dispatch
stream-bound mTLS pinning. Large or frequently changing histories can stall
validation while retaining the slot. The next real-host step is separately
authorized read-only inventory of the exact host; any later host mutation,
runtime qualification or disposable task requires separate authorization.

## Phase 13F-E security-review remediation — 2026-11-29

**Offline acceptance: NO-GO. Production execution: NO-GO.** This diff has
not received a fresh full trusted-environment Python discovery, current-diff
native CI, or a verifiably independent-model security review. The added
frontend CI job has not run on GitHub. Results for Actions run 46285167290
apply only to the baseline commit, not this diff. This section supersedes
earlier Phase 13F-E status and validation descriptions below.

The session-owned recovery ledger now fences concurrent creation, preserves
exact-key replay, and migrates pending and legacy tasks without cross-session
discovery. Existing records can be acknowledged at the maximum generation;
new creation is refused. Browser polling rechecks the server identity before
selecting a create response, bounds mutation waits, never automatically
replays ambiguous execution, and explains cross-tab CSRF rejection.
Reconciliation requires the owning session, session binding and exact project.

A retained task-bound pidfd and direct-child handle can prove exit and reaping
while the worker lease is held. An expired owner, missing handle or stale owner
generation cannot alone authorize settlement. Fault tests reproduced and
repaired unexpected-failure owner release, descriptor reuse, and acceptance
of evidence belonging to a substantially older owner. This proof remains
within the current Core process, not an independently retained supervisor
proof after restart.

Release validation scans complete history in resumable batches of at most
32 rows, with 33 fetched including lookahead and a 128-KiB serialized-record
limit. Recording-time history checks and the dedicated release connection
also cap SQLite strings and rows at 16 MiB, as do inspection and
pending-request reads. The earlier 4-MiB limit incorrectly rejected valid
legacy multibyte task rows; a measured aggregate legacy row exceeding 11 MiB
fits the revised limit. New plan, route, checkpoint and result records enforce
UTF-8 byte limits. Tests reproduced SQLite's default 1,000,000,000-byte
materialization limit and verify oversized current and historical evidence
fails closed. Pending requests and audit details require bounded canonical
JSON; schema v18 indexes pending requests. Claim bindings include failed and
refused operations; evidence freshness, legal nonpositive rowids and
canonical duplicate-key handling are checked. The
design still assumes trusted Core/SQLite storage: deletion or wholesale
rewrite of both a request and its evidence is undetectable without a
separately protected anchor. Contention, unrelated writes or the evidence
freshness window may prevent completion while retaining the slot.

A loopback mTLS regression demonstrated that a CA/hostname-valid but
differently pinned peer received a signed removal before the leaf was checked.
Real mTLS reconciliation now refuses with `broker_peer_pinning_unavailable`
**before dispatch**; inspection reports the capability unavailable. Controlled
fake-Broker reconciliation remains testable. Restoring real reconciliation
requires independently reviewed leaf-pin enforcement on the actual dispatch
stream before sending request bytes.

Deterministic tests reproduced stale owner and approval authority after an
actual SQLite write-lock wait; task and Broker authority now sample their
clocks after acquiring that lock. Queued cancellation settles only when
durable command and owner generations prove no owner was acquired; a missing
or expired handle remains inconclusive. Another isolated test reproduced
staging after a cancellation-resistant snapshot fetch. Broker preparation
now checks a monitor-owned cancellation fence and revalidates the live lease
before staging. A mocked cancellation-resistant container creation also
resumed after containment and reached start; another mock reproduced
revocation between creation and the next lease-monitor tick. Start now
revalidates the lease and checks cancellation before and after starting,
leaving ambiguous outcomes quarantined. A late returned container identifier
can be recorded against its exact reservation without restoring ownership or
releasing the slot; it remains an unverified candidate, not termination
evidence. If recording fails, custody remains uncertain. No container
runtime was invoked; these tests do not establish live Broker isolation.

Local validation used Python 3.12.3 and Node 22.22.1:

- `PYTHONPATH=tests .venv-3.12-ubuntu/bin/python -B -m unittest -q
  tests.test_production_tasks tests.test_web_production_tasks
  tests.test_task_reconciliation tests.test_broker_transport
  tests.test_index_worker
  tests.test_broker_prepare_workers.BrokerLeaseFenceIsolationTests` passed
  **243 tests**. Seven focused tests passed after the final wall-clock start
  check. An earlier 235-test run had three stale schema-version/size-threshold
  expectations; each passed after correction before the rerun.
- `tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
  tests.test_web_chat tests.test_planner tests.test_coding_agent_reviewer
  tests.test_web_coordination tests.test_web_snapshot_journal
  tests.test_broker_authority` passed **252 tests**. The OpenAPI test compares
  the checked-in contract to FastAPI.
- `tests.test_broker_authority tests.test_broker_authority_lifetimes` ran
  38 tests with six errors: the unchanged Broker fixtures refused the
  untrusted `/tmp` ancestor. One failed fixture also left a logged test-task
  exception. The separate `tests.test_broker_authority` rerun passed
  **3 tests**. The ancestry failure is an environment limitation, not
  evidence of a production-code regression; no predicate was changed.
- `cd web && npm run typecheck && npm test && npm run build` passed,
  including **61 Vitest tests**.
  `web/node_modules/.bin/openapi-typescript web/openapi.json -o
  web/src/api/schema.d.ts --check` and `git diff --check` passed. `actionlint`
  is unavailable locally; the new workflow has not yet run on GitHub.
- The isolated cancellation-resistant Broker fetch, Core Broker authority
  and OpenAPI batch passed **6 tests**. A separate direct Broker fixture
  attempt failed on `/tmp` ancestry; no filesystem predicate was weakened.
  A further real-lock test verified that an expired task owner cannot
  consume an exact-snapshot grant after waiting for the SQLite writer.

A focused static SynAI Security Reviewer review identified custody, history,
recovery and transport concerns that were investigated with failing-then-
passing tests. The reviewer model identity and independent-model status were
not available; a follow-up review of the repairs is pending.
Test doubles, local worker observations and loopback TLS do not establish
real-host isolation. Full local discovery needs an explicitly approved private
scratch directory outside the checkout with trusted ancestry, or a fresh
trusted CI run. The deterministic-native job requires its pinned SQLite
3.45.1 and the named Rust 1.99.0 toolchain; local SQLite and `pkg-config`
report 3.46.1, and `/usr/bin/python3.12` is unavailable.
The installed `stable` Rust compiler and Cargo report 1.99.0, but the
separately named `1.99.0` rustup toolchain is not installed. No host
configuration or Podman operation was performed.

Cross-login recovery can strand an uncertain slot, a synchronous worker may
hang without independently bounded supervision, restart/execution-stage
custody remains unproven, and exact-allocation cleanup after authority drift is
not qualified. The minimum real-host next step is separately authorized
read-only inventory of the exact host; subsequent qualification and the first
disposable coding task require separate approvals.

## Phase 13F-E offline acceptance remediation — 2026-11-29

**Offline acceptance: not yet established. Production: NO-GO.** The current
changes have focused local evidence, but have not completed a fresh full
trusted-environment Python discovery or a verifiably independent-model
review. The frontend CI job has been added but has not run on GitHub.
The user-reported Actions run 46285167290 and its 1,184 tests, 31 skips,
deterministic-native and toolcache results apply to the prior commit
`f3e6bb8baef0487a2840352cf7b5444a15e21dbf`, not this diff.

The remediation adds session-bound server creation recovery, generation
fencing and explicit acknowledgment; task-owner/project-scoped operator
reconciliation; retained-pidfd/direct-child custody proof for a fenced
pre-admission task; and complete history validation in resumable passes of
at most 32 validated rows (33 fetched including lookahead). It retains a slot
when custody or history is unverified.
The UI no longer requires browser storage and ignores delayed create responses
superseded by a recovery generation or pending identity it has observed.
Pre-v16 tasks belonging to the current session are conservatively surfaced
for acknowledgment before a new creation; exact legacy-key replay remains
valid. The migration test covers multiple legacy tasks, another session,
replayed acknowledgment and delayed creation.
See the [API/design note](../../milestones/phase-13/phase-13f-e-agent-tasks.md) for the precise
contract and fail-closed limitations.

Local adversarial tests first reproduced an unindexed claim join, a missing
claim-to-operation binding accepted during release, mismatched historical
request/evidence bindings, and selection of an old cross-tab create response.
The repaired code passed the associated indexed-query-plan, binding,
historical-tampering and delayed-response tests. Earlier rejected, unbound
Broker evidence now blocks release rather than being dropped. This history
check assumes the existing trusted Core/SQLite storage protects complete
records from deletion or wholesale rewrite; it cannot detect deletion of
both a request and its evidence without an independently protected anchor.

Executed with Python 3.12.3:

- The initial task/API/reconciliation/OpenAPI/distributed/foundation/Chat/
  transport/worker batch ran 316 tests with one error: the mutual-TLS
  reconciliation test had not been updated to pass `project_id`. Both
  affected call sites were fixed, and the focused test passed.
- `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_task_reconciliation
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
  tests.test_web_chat tests.test_broker_transport tests.test_index_worker`
  passed **319 tests** after that correction and before the final
  historical-binding changes.
- `.venv-3.12-ubuntu/bin/python -m unittest tests.test_task_reconciliation
  tests.test_broker_transport` passed **72 tests** after those changes.
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_production_tasks`
  passed **27 tests**, including the new default-NO-GO test for prepare,
  decision, execute and cancel, with no task-state change or Broker request;
  this run preceded the final migration repair.
- `.venv-3.12-ubuntu/bin/python -m unittest tests.test_planner
  tests.test_coding_agent_reviewer tests.test_web_coordination
  tests.test_web_snapshot_journal` passed **131 tests**. Four focused
  creation/migration race tests and the expanded legacy migration test
  passed after the repair.
- `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_web_distributed
  tests.test_web_openapi` passed **195 tests** after the migration repair;
  the subsequently expanded concurrent legacy acknowledgment/creation test
  passed separately.
- `npm --prefix web run typecheck`, `npm --prefix web test -- --reporter=dot`
  and `npm --prefix web run build` passed; Vitest ran **52 tests**, including
  ambiguous execution across polling and reload without a duplicate request.
  Regenerating
  TypeScript from the checked-in OpenAPI and comparing it to
  `web/src/api/schema.d.ts` produced an exact match; the Python OpenAPI
  contract test also passed in the 319-test batch.

Expected fault-injection warnings appeared in the Python tests. The local
worker subprocess observation and fake/loopback Broker tests do not establish
real-host isolation. Full local discovery was not repeated under `/tmp`:
the existing Broker fixture rejects its ancestor as untrusted. A separately
approved private scratch directory outside the checkout with verified
ancestry, or a fresh trusted CI run, is needed; no security predicates or
host permissions were changed. Playwright and real-host tests were not run.

Missing worker handles, restart/execution-stage custody, same-UID history
tampering and exact-allocation cleanup after authority drift remain unresolved
and fail closed. Frequent writes or a very large history may prevent the
bounded scan from finishing within the existing evidence-freshness window;
the slot remains held. Cross-login recovery is deliberately unavailable, and a
missed cross-tab session notification cannot retroactively invalidate an
already-sent response. The minimum real-host step is separately authorized,
read-only inventory of the exact host; later qualification, cleanup evidence
and a disposable task each need their own approval.

The latest workbench stale-version event-page regression also passed with
frontend typecheck, 25 tests and production build on 2026-11-29. It verifies
that a stale page is rejected and task controls remain disabled.

The task-view freshness continuation uses shared per-project version and
binding checks across list, detail and events. Delayed or incomplete pairs
cannot keep an older result or actions current after a newer version is
observed. Disappearance/404 and supported cross-tab invalidation clear local
task views. Task list, detail and event reads now require a matching
server session binding; this checks each request, not a later cookie change
after dispatch, and does not cover every application view. A static review
identified the races and session limitation, concurrent login and
project-switch races. A mocked list-cutoff
eviction experiment was removed after review confirmed the current admission
cap. Python 3.12's focused 256-task capacity/replay test passed.
`cd web && npm run typecheck && npm test -- --reporter=dot && npm run build`
passed with 58 tests after correcting initial test-fixture failures.
Ambiguous creation is written before dispatch to tab-local session storage and
can be retried under the same non-bearer server session binding after reload;
this is not cross-tab deduplication, principal-isolated storage or crash-proof
durability. Python 3.12 task, API, reconciliation, OpenAPI,
distributed, foundation, Chat, Broker transport and index-worker batch passed
300 tests before the binding change and 302 after it:
`.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
tests.test_web_production_tasks tests.test_task_reconciliation
tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
tests.test_web_chat tests.test_broker_transport tests.test_index_worker`.
Expected fault-injection warnings appeared; the worker observation is not
production isolation evidence. Separately, the production-task API,
foundation and OpenAPI batch passed 35 tests, and a task/authority/
reconciliation/foundation/OpenAPI batch passed 146, then 147 after bound
reads were added. Static review found and prompted fixes for missed
session-change reads, missing retry-record checks and incomplete creation
response validation. On recheck, a missing recovery record is now restored
before retry while the original remains in memory. A further narrow review
found that failed restoration can leave an unknown outcome lost after reload;
the UI now warns against reloading and asks for reconciliation, but cannot
enforce that after loss. In-flight old-session responses and lost recovery
state remain open risks. Reviewer model independence was not verified. No
production Broker runtime was exercised.

## Phase 13F-E supervision continuation — 2026-11-29

The workbench now pages durable events in batches of 200, rejecting foreign or
inconsistent page versions and disabling actions while a page is unavailable.
Reconciliation inspection reports unresolved worker custody and revalidates
release eligibility against current durable state. It no longer presents new
removal evidence as releasable when worker custody is unproven; the read
response is `no-store`. Schema v15 adds task-history indexes. Inspection is
limited to the latest 50 requests and decisions, and corresponding evidence;
it conservatively does not evaluate releaseability when history is truncated.
Evidence and decision freshness are checked after lock acquisition and again
before recording or settlement.

Python 3.12.3 task/API/reconciliation/OpenAPI/distributed/foundation batch:
235 passed; two later actual SQLite lock-contention and indexed-query-plan
tests passed separately. The lock test traces `BEGIN IMMEDIATE` while a
separate write lock is held; scheduling means it does not prove SQLite slept.
Frontend typecheck, 24 tests and production build passed. An earlier frontend
run failed on a too-broad test mock assertion; it passed after correction.
No live Broker or host isolation was tested.

A focused static security review found that existing operator reconciliation
routes accept known IDs from any authenticated session, without a separate
operator role or project entitlement. A global discovery endpoint would expand
cross-session/project exposure and was not added. Independent worker-custody
proof, exact-allocation cleanup under authority drift, operator project
isolation, independent-model review and runtime qualification remain open.
Complete evidence-history validation during recording and decision still
performs unbounded work under a write transaction and needs a bounded,
fail-closed design; the inspection limit does not fix that pre-existing risk.
An exploratory Python 3.12/SQLite probe confirmed `json.loads` takes the last
duplicate object key while `json_extract` takes the first. An expression-index
replacement must not silently change the current historical tamper checks.
The focused static reviewer identified a possible versioned Python-projection
index conditional on trusted Core/index custody and a full migration plus
adversarial verification. It would not prove hostile same-UID isolation;
neither that index nor a permanent recovery cap was introduced.
The focused review found no new issue in its final recheck; independent reviewer
model identity was not verified.
Production execution remains **NO-GO**.

## Phase 13F-E creation-profile pin — 2026-11-29

Schema v14 pins the target image profile at creation; pre-existing tasks
without that pin fail closed rather than inheriting current configuration.
The [API/design note](../../milestones/phase-13/phase-13f-e-agent-tasks.md) describes the migration
and limitations. Python 3.12.3 task/API/reconciliation/OpenAPI batch: 107
passed; distributed/foundation batch: 104 passed; planner: 40 passed.
The final task/API/reconciliation/OpenAPI/planner/reviewer batch passed 192:
`.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
tests.test_web_production_tasks tests.test_task_reconciliation
tests.test_web_openapi tests.test_planner tests.test_coding_agent_reviewer`.
Two later focused unresolved-worker/cancellation tests also passed.
The Chat, coordination, snapshot-journal, Broker transport and index-worker
batch ran 122 tests successfully:
`.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_chat
tests.test_web_coordination tests.test_web_snapshot_journal
tests.test_broker_transport tests.test_index_worker`.
Frontend typecheck, 22 tests and production build passed. A later attempted
full discovery with repository-local scratch was stopped after recognizing
that Core fixtures must remain outside the checkout; its interrupted fixture
was removed. The earlier full discovery failure is documented below;
deterministic-native CI was not rerun. Static security review found drift
during allocation may prevent normal cleanup; this remains uncertain and
requires a separately authorized cleanup design. Reviewer findings led to
per-query preparation checks and execution ownership, cancellation and
authority checks around model calls including review retries, intelligence
queries and context collection. Cancellation is resolved transactionally,
without releasing an unresolved worker. These checks are point-in-time;
already in-flight model and worker requests cannot be recalled.
The focused static reviewer rechecked the final cancellation-outcome fix and
found no concrete regression; its unresolved-worker test gap was subsequently
covered locally.
Neither independent-model nor real-host qualification was established.
Production execution remains **NO-GO**.

## Phase 13F-E lifecycle API and workbench increment — 2026-11-29

**PARTIALLY COMPLETE — EXTERNAL ACCEPTANCE BLOCKED.** At this checkpoint the
offline milestone was also unfinished: snapshot-worker custody and settlement
after an expired owner had no independently enforced proof, creation-time
image-profile pinning and cross-login operator discovery were open, and broader
adversarial UI/API coverage and independently verified review were outstanding.
The later profile-pin increment above resolves creation-time pinning.
Production Broker and real task execution remain **NO-GO**.

The [API/design notes](../../milestones/phase-13/phase-13f-e-agent-tasks.md) describe the
session-scoped lifecycle endpoints, approval, events and bounded workbench.
Tests inject the existing runner and a fake Broker; ordinary Core composition
returns a fixed unavailable capability and never creates that controller or
a transport. Unresolved worker custody leaves pre-admission work nonterminal
and blocks automatic reconciliation of recovered execution. No host changes,
Podman execution or client patch application were performed.

Python 3.12.3 commands executed:

- `python -m unittest tests.test_web_production_tasks tests.test_production_tasks
  tests.test_task_reconciliation tests.test_web_openapi`: 102 passed.
- `python -m unittest tests.test_broker_transport`: 23 passed on retry.
  An earlier broader batch encountered a transient loopback port collision
  and timed out in one transport fixture.
- `python -m unittest tests.test_index_worker`: 29 passed. This exercises the
  supervised worker locally, not production Broker isolation.
- The two affected distributed/foundation route-boundary tests passed.
- `python -m unittest discover -s tests` during development ran 1,142 tests:
  39 failures, 288 errors, four skips. Broker/quota fixture failures include
  `/tmp` ancestry rejected as untrusted. Two old route assertions were
  subsequently updated for the explicitly scoped task-execute route and pass
  individually. The OpenAPI check raced regeneration during that run and
  passes in the focused batch. The full suite was not rerun after these edits.

The actual interpreter was `.venv-3.12-ubuntu/bin/python` in every command
above. `cd web && npm run typecheck && npm test -- --reporter=dot && npm run
build` passed: 19 tests. The checked-in OpenAPI and TypeScript contracts were
regenerated. Deterministic-native CI and browser automation were not run.

A read-only `SynAI Security Reviewer` identified cancellation races, worker
cleanup, recovery, provenance and output-labeling defects. Several were
repaired with focused tests; the worker-custody/settlement problem remains
intentionally fail-closed and unresolved. Review was static; an independent
model and real host isolation were not verified.

## Phase 13F-E read-only increment — 2026-11-29

**PARTIALLY COMPLETE — offline control plane unfinished; production NO-GO.**
See [design and API notes](../../milestones/phase-13/phase-13f-e-agent-tasks.md). This increment
adds authenticated capability and session-scoped production-task summaries,
an unsent workbench draft, and no execution route or Broker transport. It also
fixes a reproduced approval defect: changing the image profile previously
allowed a task to complete against the Broker double without new approval.

Python 3.12.3: `tests.test_production_tasks`, `tests.test_web_production_tasks`,
`tests.test_broker_transport`, `tests.test_task_reconciliation` and
`tests.test_web_openapi`: 101 passed after the authority fix. Before that fix,
the affected production and web regression batch ran 271 tests successfully.
`tests.test_index_worker` passed 27 tests.
Frontend `npm run typecheck`, `npm test -- --reporter=dot` (13 tests) and
`npm run build` passed. These are offline test-double results, not host
qualification. Full discovery during development ran 1,122 tests with 36
failures, 288 errors and 4 skips; the failing modules include Broker fixtures
whose `/tmp` ancestry is rejected as untrusted. No checks were weakened or
scratch directory relocated. This run predates the final authority tests.
The read-only `SynAI Security Reviewer` found a hung polling request could
hide uncertainty (fixed with timeout/retry), and identified session-expiry
discovery and creation-time profile pin/presentation as unresolved. A
re-check found no new demonstrated issue in the profile admission race fix.
This was static review, not real-host or independently verified model evidence.

## Phase 13F-D exact-allocation cleanup and operator reconciliation — 2026-11-29

| Status item | State |
| --- | --- |
| Offline reconciliation protocol and operator workflow | **Implemented and deterministically tested.** Fake runtime, Broker double, and real loopback mTLS with test PKI. |
| Repository CI | **Not yet run** on this commit. It is committed locally and not pushed. |
| Real Podman cleanup / host evidence | **Not performed.** No container was started and the host was not modified. |
| Operator routes | **Wired** into the running Core through `create_broker_control_app`, which shares the control listener's task authority. Under NO-GO, authenticated inspection, audit and `retain` decisions are live. Every `release` is refused, because no Broker identity is pinned. Fresh Broker evidence is refused (`503 production_broker_not_qualified`) because the launcher injects no transport, and removal needs a separate default-off authorization. See the wiring addendum below. |
| Production Broker and Agent Tasks | **NO-GO.** |

Design and contract: [Phase 13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md).
The starting commit was `15636ec` (CI run 46217236916, user-reported green;
1,063 tests, 31 skips).

### What was implemented

- **Versioned contract** (`synai/broker/reconciliation.py`).
  - Core-signed, allocation-bound requests with a lifetime of at most 120 s.
  - Sealed evidence that distinguishes `verified_running`,
    `verified_stopped_allocated`, `verified_absent`,
    `inspection_inconclusive`, `runtime_unavailable`, `ownership_mismatch` and
    `cleanup_uncertain`.
  - `proves_release` and `reconciliation_fence`.
- **Broker.**
  - Registry ledger `broker_reconciliation_requests`. Requests are
    single-use, generations are monotonic, and the fence is installed before
    any inspection.
  - Owner RPC operations.
  - Exact-ID and label `observe_recorded` and `remove_recorded`.
  - Storage cleanup of quarantined roots only after proven absence.
  - `BrokerService.reconcile` and the route
    `POST /v1/tasks/{task_id}/reconciliation`.
  - `broker_identity` is the SHA-256 of the served DER leaf.
- **Core.**
  - `sign_reconciliation_request`, limited to Core's own issuer.
  - `MutualTLSBrokerTransport.reconcile`, which captures the peer leaf.
  - `DisabledBrokerTransport.reconcile`, which fails closed.
  - `TaskReconciliationService`: read-only inspection, write-ahead requests,
    evidence verification, idempotent operator decisions and an audit log.
  - `ProductionTaskAuthority.release_after_verified_removal`.
  - DB schema v13 (four reconciliation tables plus
    `broker_claim_acknowledgements`, with backfill).
  - Authenticated, CSRF-protected operator routes and schemas, with
    OpenAPI and TypeScript types regenerated.

### Security review

The `SynAI Security Reviewer` subagent made a static, single-model review
followed by a re-check. It found no critical or high finding. All findings
are fixed, each with a mutation-checked regression:

- **M1** (medium, latent behind the storage-launch gate). A Podman "missing"
  answer was accepted without verified storage roles. Now
  `reconciliation_runtime_trusted()` is required before and after every probe,
  including the shared absence path (re-check gap 1).
- **L1.** The Broker could act on a request after its deadline. Now the clock
  is re-read after the lock, the registry uses its own clock, and the deadline
  is re-checked before removal and before every storage cleanup or slot
  release (re-check gap 2).
- **L2.** A revoked-after-running start could be accepted as
  `never_created`. Broker acknowledgements are now durable in
  `broker_claim_acknowledgements`, backfilled conservatively on migration.
- **L3.** The reconciliation fence has a public preimage. Claims whose token
  carries the reconciliation prefix are now refused.
- **Re-check item 3** (in-place v13 change). v13 was never committed; the
  migration now backfills acknowledgements.
- **Documented.** Core keeps no independent container-ID record. A
  first-evidence substitution relies on the authenticated Broker's registry
  check; later evidence must match.

### Executed verification (Python 3.12.3, this run)

- `TMPDIR=<repo> python -m unittest tests.test_broker_reconciliation`: 27 OK.
- `TMPDIR=<repo> python -m unittest tests.test_broker_reconciliation tests.test_broker_registry_owner tests.test_broker`: 147 OK. This was before the
  re-check fixes; the reconciliation module was re-run afterwards.
- `python -m unittest tests.test_broker_transport tests.test_production_tasks tests.test_task_reconciliation tests.test_web_openapi tests.test_web_foundation tests.test_web_distributed tests.test_web_snapshot_journal`: 242 OK. These suites must run without the `TMPDIR`
  override, because web storage refuses to overlap the source tree.
- `tests.test_task_reconciliation`: 20 OK. It includes forged, stale, replay,
  cross-task and container-substitution cases, a Core crash, cancellation,
  timeout, revocation, idempotent decisions, the routes (authentication, CSRF,
  origin, confirmation), and a successful recovery that admits the next task.
- Loopback mTLS reconciliation
  (`test_reconciliation_evidence_is_bound_to_the_observed_broker_leaf`): OK.
  A trusted-chain peer pinned to a different identity is refused.
- `npm run typecheck` in `web/`: OK after the types were regenerated.
- Mutation checks:
  - disabling the Core conflict check;
  - the acknowledgement join;
  - the M1 trust gate;
  - the L1 deadline;
  - the L3 prefix;
  - gap 1;
  - gap 2.

  Each makes its regression fail.
- Full discovery: `python -m unittest discover -s tests` ran 1,112 tests with 4 skips.
  All 324 failures and errors are `Filesystem ancestor is untrusted`, from the
  13 known sandbox-blocked Broker/quota modules plus the new
  `test_broker_reconciliation`, which uses the same fixtures under the default
  `/tmp`. Re-running those 14 modules with `TMPDIR=<repo>` passed 413 tests;
  `test_broker_prepare_workers` was run via discovery (12 OK). No other module
  failed.

Not executed: real Podman, the real-host mTLS handshake, deterministic-native
CI jobs (`prototypes/` is unchanged), and browser tests.

### Operator route wiring addendum (revision of the 13F-D commit)

The first 13F-D commit left the operator routes unconstructed, so they always
returned 503. A review flagged this. The routes are now wired into the running
Core, and the Phase 13F-C NO-GO guard (no mTLS transport reachable from
routes, the CLI or `broker_control.py`) is preserved.

- **Composition.** `create_broker_control_app` installs
  `WebServices.task_reconciliation_builder`. The builder shares the control
  listener's `CoreBrokerAuthority` and `ProductionTaskAuthority`.
  `synai/web/cli.py` is unchanged and injects no transport.
- **NO-GO default.**
  - Transport: `DisabledBrokerTransport`, with no pinned identity.
  - Live: authenticated inspection, audit and `retain`.
  - Refused before the write-ahead: evidence requests
    (`503 production_broker_not_qualified`).
  - Refused: every `release`.
- **Qualified injection (code only).**
  - A transport requires a pinned SHA-256 Broker leaf identity.
  - `remove` additionally requires `allow_reconciliation_removal=True`.
    Otherwise it gets `403 reconciliation_removal_not_authorized` before the
    write-ahead.
- **Service.**
  - `TaskReconciliationService(allow_removal=False)` is now the default.
  - `inspect()` reports `capabilities`. It withholds evidence recorded under
    an unpinned or different Broker identity (`broker_identity_unpinned` or
    `broker_identity_mismatch`), matching `decide`.
  - `WebServices.close()` closes an injected transport, even if the service
    was never built. A failing close cannot skip the rest of shutdown or keep
    the data-root lock.
- **Security review.** The `SynAI Security Reviewer` (static, single model)
  found no critical, high or medium issues. It found three lows, all fixed:
  - **L1:** the shutdown close path and ownership of an injected transport.
  - **L2:** the inspect view could advertise evidence that `decide` refuses.
  - **L3:** the docs overstated what works under NO-GO.

  Re-check: all three fixes confirmed with no new issue; two informational notes (a reused app object keeps its closed transport and fails safe as `broker_transport_closed`; cancellation during `close()` can still skip lock release, as before).
- **Tests this revision** (Python 3.12.11):
  - `tests.test_task_reconciliation`: 28 OK. This includes six
    `LauncherCompositionTests` that boot the real `create_app` +
    `create_broker_control_app` composition, and the identity-restart
    regression.
  - Affected Core and web suites: 269 OK (`test_task_reconciliation`, `test_broker_transport`, `test_production_tasks`, `test_web_distributed`, `test_web_foundation`, `test_web_openapi`, `test_web_coordination`, `test_web_snapshot_journal`, `test_web_chat`).
  - `TMPDIR=/home/luser/synai python -m unittest tests.test_broker_reconciliation`:
    27 OK.
  - The Phase 13F-C guard
    `test_transport_is_not_reachable_from_routes_chat_or_entrypoints`
    passes.
  - Mutation checks: each of the six new guards was removed in turn (the
    builder install, the removal gate, the disabled-transport early refusal,
    the inspect identity check, the close exception guard, and transport
    ownership). Each removal makes a test fail.
  - Full discovery (default `/tmp`) ran 1,118 tests with 4 skips: 36 failures
    and 288 errors. All of them are in the 14 known sandbox-blocked
    Broker/quota modules (288 are `Filesystem ancestor is untrusted`; the rest
    are Rust-fixture and VFS consequences of the same fixtures). No other
    module failed.

## Phase 13F-C production Core-to-Broker mTLS transport — 2026-11-29

| Status item | State |
| --- | --- |
| Offline protocol integration | **Implemented and deterministically tested** (real loopback mTLS, real Core control app, real Broker FastAPI app, deterministic execution double). |
| Repository CI | **Not yet run** on this commit. It is committed locally and not pushed. |
| Real-host handshake / `BrokerService` | **Not performed.** |
| Host isolation | **Not accepted.** |
| Production Agent Tasks | **Not enabled.** Nothing constructs the transport outside tests. Production Broker remains **NO-GO**. |

Design and contract: [Phase 13F-C](../../milestones/phase-13/phase-13f-c-broker-transport.md).
The starting commit was `f4b103f` (CI run 46209359062, user-reported green).

### What was implemented

- **`MutualTLSBrokerTransport`** (`synai/web/broker_transport.py`).
  - Connects to one fixed loopback endpoint over TLS 1.3, trusting only the configured CA, with strict X509 and optional leaf CRL. It checks IP or DNS identity and presents the Core client certificate.
  - No proxies, redirects or retries.
  - Requests are bounded to 2 MiB; replies are streamed and bounded to 2 MiB with strict JSON.
  - Timeouts: connect, read, write, pre-dispatch and overall operation.
  - Operations are serialized; `aclose()` shuts down deterministically.
  - A mutually authenticated `GET /health` probe runs under the pre-dispatch budget, separating "never sent" from "may have been sent".
- **Adapter.** `BrokerTransportInterrupted` is classified as `uncertain`. The pre-dispatch budget must be below the operation timeout. A local claim-fail applies only to `issued` claims.
- **Production authority wiring.** `SYNAI_CORE_BROKER_EXECUTION_TARGETS` leads to a `ProductionTaskAuthority` in the Core Broker control app. It is mutually exclusive with the synthetic test token, and without it production claims fail closed.
- **Shared credential standard.** `synai/web/credentials.py` (no-follow, `fstat`, owner and parent-directory checks).
- **Defect fixed: `synai/broker/core_client.py`.** Under httpx 0.29 `cert=` was ignored when `verify` was a path, so the Broker never presented its client certificate to Core. Every Broker→Core claim validation failed closed. Found by the new real-HTTP lifecycle tests.

### Executed verification (this run, Python 3.12.3, `.venv-3.12-ubuntu`)

| Command | Result |
| --- | --- |
| `python -B -m unittest tests.test_broker_transport` | 22 tests OK. Repeated 5 more times across the fix iterations, all OK. |
| `python -B -m unittest tests.test_broker_transport tests.test_production_tasks tests.test_broker_mtls` | 66 OK |
| `python -B -m unittest tests.test_production_tasks tests.test_broker_mtls tests.test_web_distributed tests.test_web_snapshot_journal tests.test_broker_authority tests.test_index_worker tests.test_broker_transport` | 236 OK |
| `python -B -m unittest discover -s tests` (final code) | 1,063 run (22 transport tests and 1 adapter regression are new), 4 skipped; 36 failures and 261 errors. Failures occur only in the 13 known sandbox-blocked Broker/quota modules ("Filesystem ancestor is untrusted", Rust fixture readiness). `tests.test_broker` and `tests.test_broker_authority_lifetimes` produce identical failures at the unmodified HEAD. |
| F1 regression with the fix reverted (monkeypatched) | Fails, as expected |

Scenarios covered in `tests/test_broker_transport.py`:

- **mTLS handshake:** a valid handshake, with a full SUPERVISED lifecycle over mTLS in both directions.
- **Identity failures, all refused before any POST** (0 POSTs observed):
  - client side: missing, untrusted or expired client certificate;
  - server side: wrong trust anchor, wrong server name or IP, expired or CRL-revoked server certificate, a server certificate lacking `serverAuth`, an untrusted server.
- **Authority:** missing production authority (fails closed); invalid signature; cross-task and cross-project claims; tampered arguments; Core-side expired and revoked authority.
- **Replay and duplicate delivery:** refused by the Broker replay set, and by Core with `stale_fence`.
- **Malformed and oversized input:** malformed or oversized requests, at the client and at the Broker; truncated, oversized, duplicate-key, HTML or redirect replies.
- **Timeouts:** timeout before transmission (unavailable) and after possible dispatch (uncertain).
- **Connection loss and restart:** Broker connection loss; Broker restart before and after Core admission.
- **Result integrity:** result digest or provenance mismatch.
- **Cancellation:** between operations (cleanup runs) and in flight (uncertain).
- **Shutdown:** transport shutdown with a request in flight (uncertain).
- **Credentials:** permissions, parent directory, CRL smuggling and foreign CRL.
- **Boundary:** no route, Chat, CLI or app factory constructs the transport.

Every uncertain case asserts:

- durable `uncertain`;
- the slot is retained;
- no `issued` claim remains;
- re-execution is refused;
- `reconcile_uncertain` does not reconcile;
- exactly one dispatch (no retry).

### Evidence class

Protocol-integration evidence only. Real TLS sockets and test PKI are generated
at runtime, with no keys in the repository. Execution is the deterministic
`tests/broker_double.py`. This is **not** `BrokerService`, container,
isolation, storage, cleanup or real-host handshake evidence. No Podman process
was started and no host state was changed.

### Security review

`SynAI Security Reviewer` subagent: a static read-only review followed by a
re-check of the fixes. It is a single model reading, not independent acceptance evidence. It found no critical or
high issues.

| ID | Severity | Finding | Disposition |
| --- | --- | --- | --- |
| F1 | Low | `_rejected`/`_fail_claim` used a read-then-write race. A delayed Broker running mark could be overwritten as `failed` and reported as refused. | **Fixed.** `record_operation_state(expected_states=("issued",))` for local fails, and the pre-send path re-checks the state. Regression added. |
| F2 | Low | Credential checks did not cover owner, parent directory or check/load TOCTOU. | **Fixed.** Owner and parent checks; no-follow descriptor; CA loaded from the checked bytes. |
| F3 | Low | Certificates in the CRL file became trusted CAs. | **Fixed.** CRL-only content, signed by the configured CA, loaded from a private copy. |
| F4 | Low | The control-app credential check did not reject group- or world-writable files. | **Fixed.** Uses the shared standard. |
| F5 | Info | The probe does not cover a rejection on a fresh post-probe connection. That case is classified uncertain, which is safe. | **Documented.** |
| R1 | Low (re-check) | The private CRL copy under `TMPDIR` was reopened by path, so a hostile `TMPDIR` could substitute it. | **Fixed.** A trust-store count invariant is checked before and after the CRL load. Regression added. |
| R2 | Low (re-check) | Only the immediate parent was checked, and it was checked separately from the open. | **Fixed (partially).** The file is opened relative to a checked parent descriptor, and every ancestor is mode-checked (non-sticky group/world-writable is refused). Regression added. Ancestor ownership and by-path reopens of the client chain and control-app CA remain documented host-qualification limits. |
| R3 | Info (re-check) | The CRL is loaded once and never reloaded. | **Documented.** |

Remaining test gaps noted by the review: no real `BrokerService`; OpenSSL
behaviour for certificates without an EKU; CRL expiry and reload; IPv6
loopback exercised only as configuration.

### Remaining blockers (Production Broker NO-GO)

1. Exact-allocation cleanup and reconciliation (R2, prerequisite 4).
2. Host isolation qualification (prerequisites 1–2).
3. Real-host mTLS handshake with operator-provisioned credentials, against a real `BrokerService`.
4. Broker-side revocation checking of Core client certificates (uvicorn has no CRL support).
5. Task API/UI connection (prerequisite 5).
6. Live disposable end-to-end acceptance (prerequisite 6).

## Phase 13F-B production task authority — 2026-11-28

| Status item | State |
| --- | --- |
| Offline implementation | **Completed.** |
| Repository CI | **Verified.** |
| Real Broker transport | **Not implemented.** The only production transport is `DisabledBrokerTransport`. |
| Host isolation | **Not accepted.** |
| Production Agent Tasks | **Not enabled.** Production Broker remains **NO-GO**. |

Design: [Phase 13F-B](../../milestones/phase-13/phase-13f-b-production-task-authority.md).

### Commit and CI

- **Commit:** implementation commit `8092e0198ce570519060715eb64dd1ae2215c7df` was committed and pushed manually by the operator. The previous Copilot session's commit and documentation edits had been refused by the permission system.
- **CI run:** [run 46208511690](https://github.com/bswiat1218/SynAI/actions/runs/46208511690), triggered by `push`.
  - **Confirmed here via the public GitHub API:** `head_sha` is `8092e01…`; the run concluded `success`; the `tests`, `deterministic-native` and `toolcache-trust-diagnostic` jobs each concluded `success`.
  - **User-reported, job logs not read here:** the Python 3.12 job ran 1,040 tests with 31 skips and zero failures.

### What was implemented

- **Durable task and approval records.** Schema v12 adds durable SUPERVISED task and plan-approval records. An approval is bound to:
  - principal, project, device and binding;
  - exact snapshot and manifest;
  - context, plan and plan digest;
  - model route, policy;
  - Broker target, image digest and profiles;
  - operation and path scope.

  The authority digest over these fields is recomputed before every consequential action. AGENT and AUTONOMOUS modes are refused.
- **Lifecycle.** A restart-safe lifecycle provides:
  - version-checked transitions;
  - monotonic owner leases with a bounded heartbeat;
  - an operation journal;
  - one global execution slot that `uncertain` keeps holding;
  - restart recovery that never replays an operation;
  - operator reconciliation from durable Core-recorded results only.
- **Broker claim hooks.** `CoreBrokerAuthority` checks production authority inside every claim issuance, live-claim validation, running mark and result record.
- **Broker adapter.** `BrokerExecutionAdapter` and `BrokerToolAdapter` provide structured kinds only, claim-bound replies, a reply bound of 2 MiB, and durable-result and per-kind schema checks. Unknown outcomes become `uncertain`, which is never retried.
- **Task runner.** `ProductionTaskRunner` reuses the existing agent components. Repository intelligence goes only through `SnapshotWorker`.

The full contract is in the design document.

### Evidence class

All lifecycle evidence uses the deterministic `tests/broker_double.py`. It is
protocol-integration evidence, **not** sandbox, isolation, storage or cleanup
evidence.

### Earlier local runs (pre-push, Python 3.12.3, recorded from the original session)

| Run | Result |
| --- | --- |
| `tests.test_production_tasks` | 42 OK |
| `tests.test_web_distributed` + `tests.test_web_snapshot_journal` | 140 OK |
| Local full discovery | 1,040 run. Failures and errors only in the 13 Broker/quota modules that the local sandbox blocks. CI (above) is the authoritative full-suite result. |

### Closeout review (this run, 2026-11-28)

**Reviewer.** This was a re-inspection of `8092e01` by the closeout agent, not an independent-model review. The SynAI Security Reviewer's re-check of R1 and R3 during implementation could not run because its file reads were denied. That re-check was completed here, directly.

**Findings**

| Finding | Problem | Resolution | Closeout check |
| --- | --- | --- | --- |
| M1 | Execution and cleanup authority expired with the approval. | Fixed at admission. Live authority checks the production authorization row. | Confirmed. |
| M2 | The same owner could take over a live lease, and there was no heartbeat. | Live takeover is refused. The heartbeat has a horizon. | Confirmed. |
| L1 | Recovery could reclassify a task whose owner was still live. | Live-owned tasks are skipped and reported as `owned`. | Confirmed. |
| R1 | Reconciliation could accept evidence-free or adapter-rejected results. | See the R1 notes below. | Confirmed. |
| R3 | A hung model call could hold the lease. | See the R3 notes below. | Confirmed. |
| R2 | Uncertainty after a timeout, transport failure or start cannot be resolved from Core records. | **Accepted blocker.** The slot is held, failing closed, until Broker-side exact-allocation absence evidence exists. | Unchanged. |
| C1 (new) | The runner budget check ignored the Broker operation timeout. At the deadline, one in-flight operation (up to one timeout) and then `remove` (another timeout) must fit in the 300 s cleanup grace. A timeout above 150 s (the adapter accepts up to 600 s) could let cleanup outlive execution authority. That fails closed to `uncertain`, so it is not unsafe, but the check was incorrect. | `ProductionTaskRunner` now refuses `2 × operation_timeout > CLEANUP_GRACE_SECONDS`. The default is 60 s. | The regression in `test_runner_budget_must_fit_execution_authority` fails without the fix and passes with it. |

**R1 notes.** Reconciliation now resolves an operation only when all of these hold:
- the operation is an argument-free lifecycle kind;
- its `error_code` does not start with `broker_result_` (adapter-rejected);
- the stored result digest matches;
- the stored claim parses and its digest matches the stored claim;
- the claim's `tool_kind` matches the operation;
- `_validate_result_schema` passes again.

The closeout checks also found:
- The digest encodings match those used by `issue_claim` and `validate_and_record_result`.
- Every adapter integrity failure is journaled as `broker_result_invalid`.
- An operation with no claim or an unsupported kind stays unresolved.

**R3 notes.**
- The model call runs under `asyncio.timeout`, clamped to at least 0. Its `TimeoutError` becomes `_Stop("timed_out", "task_deadline")` inside `_tool_loop`, so outer Broker-timeout handlers never see it.
- The heartbeat horizon is fixed when the run starts, and the heartbeat's own cancellation is suppressed.
- In the default configuration, cleanup fits in the grace period; C1 now enforces this.

**Residual observation, no change.** `_record_local` swallows ownership loss. If the lease is lost at the moment the adapter rejects a reply, the `broker_result_*` code is not persisted. Reconciliation may then accept Core's own durable record for that argument-free operation. That record was validated by Core under live authority and is schema-revalidated. This is accepted: Core-validated durable evidence is the standard reconciliation already relies on.

**Behaviors confirmed by code inspection and the passing tests named:**

| Behavior | Evidence |
| --- | --- |
| Task and plan approval binding | `test_denial_expiry_principal_and_presented_plan_binding`, `test_plan_change_after_approval_supersedes_the_approval`, `test_tampered_persisted_plan_cannot_be_admitted`, `test_route_policy_and_target_changes_invalidate_authorization`. |
| Claim issuance and fencing | `test_claim_forgery_tamper_and_cross_task_replay_are_rejected`, `test_competing_owner_and_stale_owner_are_refused`, `test_restart_after_claim_issuance_fences_claim_without_replay`. |
| Cancellation after dispatch → `uncertain` | `test_timeout_interruption_and_cancellation_are_uncertain`. |
| Cancellation between operations → `cancelled` with `remove` | `test_cancellation_between_operations_cleans_up`. |
| Revocation during execution never completes; slot held | `test_revocation_during_execution_never_reports_completion`. |
| `uncertain` keeps the slot | `test_restart_after_dispatch_is_uncertain_and_holds_the_slot`. |
| Durable result integrity | `test_malformed_oversized_mismatched_and_tampered_results_are_uncertain`, `test_unrecorded_broker_change_is_a_scope_violation`, `test_collected_preimage_must_match_the_exact_snapshot`. |
| Reconciliation needs verified removal evidence and never contacts the Broker | `test_reconciliation_uses_only_durable_broker_records`, `test_reconciliation_revalidates_durable_results_and_refuses_rejected_ones`, `test_reconciliation_refuses_without_removal_evidence`. |

**Commands executed this run** (Python 3.12.3, `.venv-3.12-ubuntu`):
- `python -B -m unittest tests.test_production_tasks tests.test_web_distributed tests.test_web_snapshot_journal`: 182 tests, OK.
- The C1 regression, run with the library fix temporarily stashed: 1 failure, as expected. It passes with the fix.

**Not run this run:** local full discovery. The only code change is a constructor check plus assertions in an existing test, so the test count is unchanged. Local full discovery is sandbox-limited for the 13 Broker/quota modules. CI on the closeout commit is required to re-verify the full suite.

### Remaining production blockers

Production Broker stays **NO-GO**. The prerequisites for the first real
disposable task are listed in
[the design document](../../milestones/phase-13/phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites).

## Hard-bounded index/context worker — 2026-11-28

**Offline implementation verified locally; host/production acceptance remains
blocked and Broker/production sandbox remain NO-GO.** The user reports corrected
baseline commit `27af2e493359a3482ddfcf8fba515596290d31c2` and
[run 46187711895](https://github.com/bswiat1218/SynAI/actions/runs/46187711895)
passed Python/deterministic-native. Those remote logs were not retrieved here.
Started from that exact clean local `main`; local commits only, no push.

### GitHub CI interpreter trust correction — 2026-11-28T22:20Z

**Correction committed locally; not repository CI-verified.** Both GitHub jobs
must pass on the corrected commit, and the diagnostic job must record the
runner facts below, before the worker can be marked repository CI-verified.

Run [46192893406](https://github.com/bswiat1218/SynAI/actions/runs/46192893406)
on `88386b1`: deterministic-native passed; the Python job ran 997 tests with
1 failure, 46 errors and 31 skips. An earlier attempt to fetch the job log
without credentials returned HTTP 403. The full `tests` job log (job
141127509620) was then downloaded through the authenticated API and read.

**Observed in that log:**
- `runs-on: ubuntu-latest` resolved to image **ubuntu-26.04 20261122.9**.
- setup-python resolved `.python-version` to **CPython 3.12.16** at
  `/opt/hostedtoolcache/Python/3.12.16/x64`, with no download step, so it was
  preinstalled in the image toolcache. Tests ran as `/home/runner/...`.
- Every one of the 47 failures and errors is in `test_index_worker`, and each
  traceback raises at `worker.py:64`: the `sys.executable` identity check, not
  the entry check.
- The 31 skips are pre-existing and environment-gated: 26 Rust/native harness
  skips, 4 opt-in container/Ollama tests and 1 unbuilt-VFS skip. None are worker
  skips.

**Not observed:** that run did not print the interpreter's symlink status,
owner, group, mode or the runner's UID/GID. `_file_identity()` raises the same
error for all three conditions (not regular, owner not in {0, UID},
`st_mode & 0o002`), so the log cannot show which one failed.

**Build provenance (inferred, exact image tag):** at `actions/runner-images`
tag `ubuntu26/20261122.9`, `build.ubuntu-26_04.pkr.hcl` runs
`Install-Toolset.ps1` (template line 161; the toolset includes Python `3.12.*`)
before `configure-system.sh` (line 220), which runs `chmod -R 777 /opt`.
The preinstalled interpreter is therefore expected to be mode `0777`. That
would fail the world-writable condition, and the refusal would be correct under
the trust model. The predicate is unchanged.

To obtain the missing observations without weakening tests, a new read-only
`toolcache-trust-diagnostic` job reruns the exact failing configuration
(`ubuntu-latest` plus the pinned setup-python and `.python-version`). It prints
the image, `id`, `sys.executable`, symlink and resolved path, type, mode,
owner/group names and IDs, each predicate condition separately, and the real
`_file_identity()` and `SnapshotWorker` results for both the interpreter and
the entry. It reports a refusal without failing. Locally the extracted script
reports `regular=True owner_allowed=True world_writable=True` and a refusal on
a `chmod -R 777` runtime copy, and acceptance on the trusted runtime.

**Parent-death test:** the CI failure (missing phase marker) is consistent with
a secondary effect: its supervisor subprocess constructs the same worker.
The old test discarded the supervisor's stderr, so CI did not show this
directly. The test now attaches the supervisor's exit code and a bounded 4-KiB
stderr tail (read with `pread`, only on failure). The world-writable editable
reproduction shows `supervisor returncode=1` with the `worker.py:64`
`worker_installation_unsafe` traceback. Termination, exact-identity and
no-replay assertions are unchanged.

**Correction:**
- The `tests` job runs on `ubuntu-24.04`, where `python3-venv` is installed
  from apt per that image's `install-python.sh`. It records `id` and the
  type, owner, IDs and mode (`stat`) plus `dpkg -S` of `/usr/bin/python3.12`
  and its resolved path. It builds a `$RUNNER_TEMP` venv and installs editable.
  The preflight asserts Python 3.12 and non-root, prints the identity facts and
  constructs `SnapshotWorker`, which applies the real executable and entry
  checks. Full discovery follows. The draft's `ls … /opt/hostedtoolcache … ||
  true` line was removed: on 24.04 without setup-python it did not observe the
  failing interpreter.
- The native job is unchanged.
- A new negative regression: a world-writable interpreter, a symlink to it and
  a directory all fail closed. So does a foreign owner (the test asserts it is
  not running as root). An entry that is changed or world-writable after
  construction refuses launch without calling `Popen`, and recovery then
  succeeds.

**Executed locally (Python 3.12 only):**
- Trusted editable mirror: a `--without-pip` venv on the extracted Ubuntu
  3.12.3 runtime (SQLite 3.46.1), editable install
  (`direct_url.json` `editable: true`), uid 1000. Earlier draft evidence used a
  since-deleted mirror and a non-editable `.venv-3.12-ubuntu`; this mirror
  replaces it.
  - `python -m unittest tests.test_index_worker -v`: **27 OK**, 52.5 s,
    including fault-injection, parent-death and the negative installation test.
  - Intelligence, context, snapshot journal, distributed, web foundation, chat,
    OpenAPI and coordination: **223 OK**, 67.1 s.
  - Full discovery: **998 run, 36 failures / 261 errors / 4 skips**, 192.0 s.
    All 297 failures and errors are in the 13 known sandbox-blocked
    `test_broker*`/`test_quota_inspector_prototype` modules. None are in the
    worker, intelligence, context, snapshot or web tests.
- World-writable editable reproduction (`chmod -R 777` runtime copy):
  `tests.test_index_worker` gives **1 failure / 47 errors**: CI's pattern plus
  the new negative test, all `worker_installation_unsafe`.
- The draft's earlier pyenv 3.12.11 run: **27 OK**.

A separate-context review of the draft found no critical, high or medium
issues. Its three low-severity findings were fixed: a diagnostic file-offset
race, a silent root-conditional assertion and the preflight not checking the
entry. The diagnostic job added in this revision is read-only. It uses the
workflow's `contents: read` permission and the same pinned actions, and it does
not run worker tests. Reviewer independence cannot be verified.

### Re-verification and fixture repair — 2026-11-28T21:37Z

Re-running worker commit `3465a705fae46a30216d0720d44a04d359608534` under the
default pyenv Python **3.12.11** (SQLite 3.46.1, *editable* install) produced
**26 run, 21 failures / 4 errors**: every fault-fixture case returned
`ipc_truncated` before readiness. Root cause was test-only:
`tests/fixtures/index_worker_fault.py` ran under `-I -S` with only `purelib`
on `sys.path`, so an editable install (whose `.pth` is skipped by `-S`) could
not import `synai`. The production entry already prepends its own package
root. The fixture now mirrors that path setup; no production source changed.
Earlier 26-OK evidence came from the non-editable `.venv-3.12-ubuntu`, which
masked the defect.

Executed after the repair:

- `python3.12 -m unittest tests.test_index_worker -v` (3.12.11, editable):
  **26 OK**, 61.684 s. Maximum fixture: 2.84 s wall, 2.66 CPU s,
  202580 KiB peak RSS, seccomp 2, exit 0, reaped.
- `.venv-3.12-ubuntu/bin/python -B -m unittest tests.test_index_worker`
  (3.12.3): **26 OK**; maximum fixture 2.59 s wall, 204160 KiB peak RSS.
- `python3.12 -m unittest tests.test_repository_intelligence
  tests.test_context_engine tests.test_web_snapshot_journal
  tests.test_web_distributed tests.test_web_foundation tests.test_web_chat
  tests.test_web_openapi tests.test_web_coordination`: **223 OK**, 81.642 s.
- `python3.12 -m unittest discover -s tests`: **997 run, 36 failures /
  261 errors / 4 skips**, 217.221 s. Every failure/error is in the 13 known
  sandbox-blocked Broker/quota modules (`test_broker*`,
  `test_quota_inspector_prototype`; e.g. "Rust fixture harness exited before
  readiness", `filesystem_ownership_invalid`). Zero worker, intelligence,
  context, snapshot or web failures. Blocked modules were not retried.

### Implementation and resource observations

See [the worker contract](../../architecture/components/index-context-worker.md) for lifecycle, IPC, limits,
ownership/recovery, synchronous-adapter restrictions and integration boundaries.
New worker modules run all snapshot object reads, view materialization and
verification, index construction/tokenization/AST processing, queries and
context/expansion inside a real child. The supervisor does not parse source.
Existing algorithms, snapshot ownership/integrity checks, ordering, exclusions,
diagnostics and budgeting are reused.

Python **3.12.3** / SQLite **3.46.1**, installed in
`.venv-3.12-ubuntu`, exclusively used for this run. The first installed-isolation
probe found the new worker module missing. `pip install --no-deps
--no-build-isolation .` then failed because setuptools was absent; ordinary
`pip install --no-deps .` with the declared isolated build dependencies succeeded.
The fixed installed worker was refreshed after source repairs. Existing missing
LICENSE/NOTICE packaging warnings and FastAPI/httpx deprecation warnings were
not changed. `pip check` passed.

Default profile: `RLIMIT_AS=1073741824`, `RLIMIT_CPU=20`,
`RLIMIT_NOFILE=64`, `RLIMIT_CORE=0`;
30-s worker wall ceiling, 5-s startup, 2-s reap/close attempt,
256-KiB request, 1-MiB response, one worker/data root. Linux no-new-privileges
and seccomp deny process/thread creation and exec, including native clone3 and
x32 ABI requests. Parent reads effective rlimits and seccomp state from the
actual child before source dispatch. No privileged installation, host permission
change, container, Broker runtime or production execution was attempted.

Final related-regression maximum-size observation: exactly **500 files /
67108864 bytes** indexed, scan complete, wall **2.565780735 s**, CPU
**2.3763 s**, peak RSS **205120 KiB** (~200 MiB), seccomp mode **2**, exit **0**,
direct child reaped. These are local disposable-process observations, not
real-host or independent security acceptance. They justify practical defaults
for this ordinary ASCII maximum-size fixture, not success for every hostile
maximum-sized input.

### Commands and focused evidence

- `.venv-3.12-ubuntu/bin/python -B -m unittest tests.test_index_worker
  tests.test_repository_intelligence tests.test_context_engine
  tests.test_web_snapshot_journal tests.test_web_distributed -q`:
  **206 OK**, 91.794 s, before final review/no-site repairs.
- Final `.venv-3.12-ubuntu/bin/python -B -m unittest
  tests.test_index_worker -q`: **24 OK**, 51.089 s, no skips.
- `.venv-3.12-ubuntu/bin/python -B -m unittest discover -s tests -q`:
  **995 run**, 144.711 s, **40 failures / 299 errors / 4 opt-in skips**.
  Failures/errors were confined to the 13 previously documented Broker/quota
  modules and the new worker's high-numbered-descriptor issue described below.
  Full discovery was attempted once; blocked Broker selections were not retried.
- Final `.venv-3.12-ubuntu/bin/python -B -m unittest tests.test_index_worker
  tests.test_repository_intelligence tests.test_context_engine
  tests.test_web_snapshot_journal tests.test_web_distributed tests.test_web_chat
  tests.test_web_foundation tests.test_web_coordination tests.test_web_openapi
  tests.test_web_container_memory_identity tests.test_web_container_isolation
  tests.test_web_ollama_smoke -q`: **253 run, OK, 3 opt-in web container/Ollama
  skips**, 118.898 s. Includes **all 26 worker tests**, with no worker skips.
  No native/security gate was changed. `pip check` and `git diff --check` passed.
- One parallel related-regression attempt was deliberately stopped when
  bootstrap source changed; that interrupted run is not acceptance evidence.

The 26 final worker methods cover normal Python symbols/context and expansion,
maximum accepted size, deep syntax, long identifiers/token floods, real CPU
and memory enforcement, deliberately blocked capture/parser and FIFO opening,
wall/startup expiry, cancellation in capture/parsing, repeated cancellation/
shutdown, crashes/signals/exit-before-response, malformed/truncated/oversized/
trailing IPC, wrong provenance/paths, unsafe requests, source integrity
observations, expiry and revocation, global single flight, sequential descriptor/
process accounting, unresolved ownership and restart.

Blocked capture/parser/FIFO cases observe entry into the blocked phase, then
**SIGKILL, completed direct-child reap and absence from `/proc`**, within the
short test deadline plus cleanup allowance; no cooperative cancellation is used.
CPU-spin with CPU limit **1 s** and wall **6 s** exits via **SIGKILL before
the wall deadline**. A **256-MiB** address-space profile rejects a deliberate
**2-GiB** allocation with `memory_exhausted`, not minimal context.
Native fork/vfork/clone/clone3/execve/execveat return **EPERM**; Python fork/spawn/
exec and thread creation are denied, and x32 syscall injection exits via
**SIGSYS**. Twelve sequential requests leave the parent descriptor count
unchanged and every direct child reaped.

An actual parent-death fixture verifies worker termination by pidfd readiness
after killing/reaping the disposable supervisor. Restart either admits new
work only after the prior identity disappears, or refuses an unresolved orphan
zombie; it never claims that this new parent reaped an orphan. Injected cleanup
timeouts retain exact process/pidfd/lease handles, repeatedly refuse `close()`,
then release them only after actual direct-child reap.

Full discovery exposed a real worker defect: `select()` rejects IPC descriptors
numbered at least 1024. The full-suite parent encountered high-numbered IPC
descriptors; worker cases produced 4 failures and 38 error entries.
The supervisor now uses `poll()` for every IPC readiness wait. A new focused
test forces both socketpair descriptors above 1100 and verifies successful
indexing/reaping; all requested related regressions were rerun after repair.
The remaining full-run entries were the known 36 failures / 261 errors in the
13 sandbox-blocked Broker/quota modules (untrusted ancestry/tmpfs/fixture startup
refusals). This is attribution of the executed failed run, **not a claim that a
second full run passed**; unrelated blocked tests were not rerun.

### Review findings and supported fixes

A fresh separate-context `SynAI Security Reviewer` performed a bounded read-only
review and repair follow-ups:

1. Expansion could relabel retained context as another snapshot: parent now
   accepts only the exact latest envelope it successfully issued, with a bounded
   digest scoped to that supervisor instance. Tampering, relabeling, older
   envelopes and new-instance reuse are refused.
2. Unresolved cleanup lost ownership while `close()` could succeed: retain the
   exact Popen/pidfd/lease quarantine; repeated close retries exact termination/
   reap and never reports uncertain shutdown complete.
3. Final validation could miss cancellation/deadline: check after authority,
   completion persistence and tentative digest hashing, before publishing success.
4. Failed final authority could replace an issued digest: publish only on the
   successful path; preserve the prior issued envelope on all failures.
5. Enforce requested context budget/reserve and safe query record locations.
   Focused wrong-budget, expansion budget/reserve and wrong-path responses fail.
6. Full-discovery repair: replace fd-number-limited `select()` with `poll()`;
   force high-numbered descriptors in the new regression.
7. Installed entry selection: ambient metadata lookup could prefer checkout/
   build `egg-info`. Lookup now scans only the fixed interpreter's `purelib`,
   requires exactly one installed distribution and absolutizes the entry.
   Rogue uninstalled metadata does not select a worker.
8. Remove the optional 1-MiB `RLIMIT_FSIZE`, which conflicts with journaling
   source views in an existing shared Core SQLite database. A disposable
   >2-MiB database with staging-table pages explicitly above 1 MiB failed with
   the older installed guard; the final maximum-snapshot test passes with
   this metadata layout. All requested hard resource controls remain enforced.

Final static follow-up found **no remaining high-confidence blockers within
the stated scope**. The reviewer did not execute tests and model identity/
separate-model independence could not be verified. The fault fixture's imports
are trusted test setup, not proof of production bootstrap ordering; real
production-entry tests run `-I -S -B` and source confirms limits precede
application imports. A direct malicious `.pth` deployment fixture and negative
startup-child/thread fixtures remain unexecuted.

### Limitations and next integration

The sandbox denied unlinking sealed source/object fixture paths. No retry,
permission change or alternate-tool workaround was attempted. Supported changed/
missing/replaced-source tests inject observations inside the child; they are
**not live sealed-filesystem race evidence**. An operator must update sandbox
policy for the disposable sealed fixture paths before such live mutation tests
are possible.

Parent metadata/lease fsync and trusted filesystem management are synchronous,
not hard-time-bounded; late success is refused but these parent syscalls cannot
be preempted by the worker. Uninterruptible child kernel I/O remains explicitly
unresolved until actual reap. Same-UID/group hostile access, production install
custody, aarch64 execution, power-loss/storage quota and real-host qualification
are not established. No security/readiness gate was weakened.

Next separately authorized milestone: Phase 13F-B Core task/approval authority
and Broker adapter, using this worker for exact immutable snapshot context,
without synchronous indexing or host-command fallback. Production Broker
and sandbox remain **NO-GO**.

## Snapshot recovery CI correction — 2026-11-28T19:47Z

**Locally verified correction; repository-level verification awaits corrected
GitHub CI after operator push. Production sandbox remains NO-GO.**
This addendum supersedes the earlier snapshot recovery description and its
unqualified next-worker recommendation, not historical test evidence.

### Scope and root cause

Started on clean `main` at `2d2b6231f27401098ea4e09c5a7802a4997dc385`,
matching local `origin/main`. The operator reports
[run 46180051806](https://github.com/bswiat1218/SynAI/actions/runs/46180051806)
ran 954 Python tests with one failure and 31 skips, and passed
deterministic-native. Those remote logs were not retrieved during this run.
No push, host change, Broker activation, readiness change or index-worker work.

In [snapshot recovery](../../../synai/web/snapshots.py),
`_check_commit_contents()` previously allowed any shorter recorded file
without reading its bytes; it applied that staging allowance even in
`sealed` and `published`. `_owned_storage_entries()` checked entries present
on disk but allowed missing recorded descendants. Thus a shortened file
retaining its inode (or a replacement whose inode matched through reuse)
could pass ownership checks and be deleted without digest validation.
Incomplete sealed inventories could also be silently deleted and retired.

The original unlink/recreate test passed locally before repair. **Actual inode
reuse in the failing CI run is not established.** Two deterministic regressions
against the original production implementation failed: an in-place shortened
file with asserted unchanged device/inode, and a missing sealed object.
Neither emitted a quarantine warning. The final tests additionally assert
retained bytes, journal phase/digest/charges, quarantine, upload state, repeated
recovery and bounded unrelated admission.

### Correction and adversarial review

- [Recovery](../../../synai/web/snapshots.py) requires exact complete inventory,
  lengths and SHA-256 for sealed/published content, including a tree already
  sealed before its phase update. Journal content totals, upload manifest and
  project/device/binding provenance must agree.
- Staging must be a sequential, durably owned inventory prefix. Only its last
  file may be partial, and its bytes must match the corresponding prefix of
  the identity-verified, full-length, digest-verified upload (or the canonical
  manifest). Unknown entries, even empty expected names, are now quarantined:
  emptiness and a known parent do not establish descendant ownership.
- [Schema v11](../../../synai/web/database.py) adds nullable
  `recovery_contents_json`. Before the first deletion, recovery durably records
  validated file lengths/digests without changing the commit phase. This
  distinguishes crash-interrupted deletion from an unexpectedly incomplete
  snapshot. Retries may accept missing entries only after this marker, and
  remaining files must still match its exact lengths/digests. Legacy v10
  journals receive no fabricated deletion authorization.
- Deletion remains descriptor-relative with no-follow identity checks and
  now rechecks bounded bytes/digests and stable metadata through a file
  descriptor before unlink. In-process journaled failure cleanup uses the same
  content validation. Publication ordering, synchronous journal commits,
  reservations and conservative quarantine charges are preserved.
- A fresh separate-context `SynAI Security Reviewer` static review found a
  coupled expiry bug: normal expiry could change a quarantined upload to
  `expired` and remove the source required for partial recovery. A focused
  reproduction confirmed the source was deleted. Expiry now excludes uploads
  referenced by unresolved journals; after successful recovery, normal expiry
  proceeds and releases their charges. The regression verifies both stages.
  Final diff inspection and executed tests revalidated the repair.
- Review covered inode reuse, incomplete/sealed states, descriptor-relative
  deletion, crash retries and accounting. The reviewer could not independently
  verify a HEAD diff or model identity. This is separate-context static review,
  **not verified independent-model or real-runtime acceptance evidence**.

### Executed Python 3.12 verification

Interpreter `.venv-3.12-ubuntu/bin/python`: **3.12.3**, SQLite **3.46.1**,
extension-loading available; `python -m pip check` passed. No dependencies,
native workflow or security guards changed.

Commands use this interpreter with `-B`; focused module commands additionally
use `PYTHONPATH=tests`.

| Command / stage | Result |
| --- | --- |
| `-m unittest test_web_snapshot_journal.SnapshotJournalTests.test_substituted_descendant_is_preserved -v`, before repair | 1 OK; not proof of inode reuse |
| `-m unittest` selecting `test_shortened_sealed_content_retaining_inode_is_preserved` and `test_incomplete_sealed_inventory_is_preserved`, before repair | 2 failures, no expected warnings |
| Initial `-m unittest test_web_snapshot_journal test_web_distributed -q` | 125 run, 4 failures / 6 errors: newly quarantined unrecorded-empty boundaries still had rollback expectations, causing subsequent capacity/cascade failures; replaced by preservation assertions, not bypasses |
| Intermediate focused run | 133 OK |
| Expiry regression, before expiry repair | First invocation exposed the deadline-refusing status API; corrected DB-state assertions then reproduced `FileNotFoundError` for the deleted upload source |
| Initial all-web discovery | 175 run, 1 directory-move permission error, 3 opt-in skips |
| Final `-m unittest test_web_snapshot_journal test_web_distributed -q` | **140 OK**: 51 journal + 89 distributed, zero skips |
| Final `-m unittest discover -s tests -p 'test_web*.py' -q` | **178 run, 175 passed, 3 opt-in skips**, no failures/errors |
| `-m unittest discover -s tests -q` | **971 run, 670 passed, 36 failures, 261 errors, 4 opt-in skips** |
| `git diff --check` | Passed |

Re-verification of commit `ca53ec05411b938cb63a3862ce71e22b08d251c5` with
`python3.12` **3.12.11** (no `PYTHONPATH`, module form `tests.<module>`):
journal module **51 OK**; journal + distributed **140 OK**; original
`test_substituted_descendant_is_preserved` **1 OK**; all nine `test_web*`
modules **178 run, OK, 3 skips**; full discovery **971 run, 36 failures,
261 errors, 4 skips**, every failure/error in `test_broker*` or
`test_quota_inspector_prototype` (261 `Filesystem ancestor is untrusted`,
19 Rust fixture readiness, remaining ownership-code mismatches). `synai/broker`
does not import `synai.web` and was not changed. Running the new journal tests
against the `2d2b623` sources (exported to a temporary directory) gave 5
failures and 30 errors. Several errors come only from the absent v11 column.
However, the behavioral regressions
`test_shortened_sealed_content_retaining_inode_is_preserved`,
`test_incomplete_sealed_inventory_is_preserved` and
`test_recreated_file_with_reused_journal_identity_is_preserved` failed because
the old recovery **deleted** the tampered `objects/0000` (`FileNotFoundError`
on the retained-bytes assertion). The original CI test's substitute
(`b"substitute"`, 10 bytes) is shorter than the expected object
(`b"print('a')\n"`, 11 bytes), so the old digest skip applies exactly if the CI
filesystem reused the unlinked inode. This is consistent with, but does not
prove, inode reuse in run 46180051806.

The full suite's failures/errors are confined to 12 `test_broker*` modules
and `test_quota_inspector_prototype`: filesystem ownership refusals and Rust
fixture diagnostics (`parent ancestor is writable or not a real directory`)
in the existing restricted `/tmp` environment. No affected web/snapshot or
other module failed. No alternate scratch path, permission change, bypass or
fixture suppression was attempted. Full corrected verification requires CI.
Opt-in skips are the Agent container, Core container isolation, container
memory identity and live Ollama tests (the web subset contains the latter
three). Expected quarantine warnings and the existing Starlette deprecation
warning remain visible.

The sandbox denied a test moving a sealed directory from
`/tmp/<fixture>/data/web-snapshots/committed/` to `/tmp/<fixture>/retained`.
That denied operation was not retried or worked around. The absent-root
branch is now tested with a mocked absence observation while asserting real
retained bytes; it is **not** live directory-removal evidence. Native testing
of that specific move requires the operator to review/update sandbox policy
for those fixture paths. Other real child-process crash, unlink, directory
removal and recovery tests passed.

New deterministic coverage also includes distinct-inode replacement (the old
inode remains allocated), modeled inode reuse after recreation, same-length
bad digests, partial object/manifest writes, already-sealed staging, missing
durable inventory, incomplete published snapshots, altered bytes after durable
validation, pre-unlink content changes and in-process failure preservation.
Recovery crash tests cover partial staging, sealed and published states at the
durable marker, unlink, rmdir and root-removal-before-retirement boundaries.

### Handoff and remaining gates

The local correction commit also contains this report and the
[checkpoint](../archive/agent-run-state-through-2026-12-01.md); its exact SHA is supplied in the handoff.
The deterministic-native workflow is unchanged and was not rerun locally.
The operator must push the correction and obtain passing Python and
deterministic-native jobs before calling the snapshot milestone
repository-level verified. A legacy journal whose deletion was interrupted
before v11 has no durable marker and may require operator review.

Private single-owner filesystem assumptions, the final same-UID
check-to-unlink race, host physical quota/capacity bounds and power-loss
qualification remain unchanged limitations. No independent-model identity or
production evidence was established. The next engineering milestone remains
the supervised, hard-bounded index/context worker **after this correction's
required verification**; it was not started.

## Authority, checkout and environment

Reconstructed clean `main` at
`e145c319aa3a4aca8c345699a958a1decf674641`; local `origin/main` matched.
`git ls-remote origin refs/heads/main` independently returned that same hash.
No pull, reset, rebase, push, remote configuration change, or unrelated staging.
The customization commit and all earlier test counts remain historical.

`EXECUTION_PROFILE=PREAPPROVED_VM` supplied no exact operator approval manifest.
A repository approval-name search found none. The Campaign 1 note is not
authorization: P1A failed authentication, P1B is operator-reported logical
inventory without retained raw output, and Stage A is unaccepted. No LXD removal,
host-security mutation, VM preparation or later campaign was performed.

All operations were Class A in the normal command sandbox:

- Ubuntu 26.04.1; x86_64 kernel `7.0.0-42-generic`; effective capabilities zero,
  NoNewPrivs=1, Seccomp=2.
- Sandbox-visible `/`, `/home`, `/home/luser`, repository: UID 1000,
  modes 0755/0700/0700/0755. `/tmp`: UID 65534, mode 1777.
  These are sandbox observations, not deployed identity qualification.
- `.venv/bin/python` executes Python 3.14.4, resolves to `/usr/bin/python3.14`,
  prefix is the existing venv and base prefix `/usr`. `pyvenv.cfg` still
  describes pyenv 3.12.11. Runtime dependency imports and `pip check` passed;
  no venv replacement or host dependency installation.
- Missing declared build backend was observed by `pip wheel`; only then
  `setuptools>=77` was restored in the existing venv (84.2.1). `pip check` passed.
- Rust/Cargo 1.99.0, GCC 15.2.0, SQLite runtime/pkg-config 3.46.1,
  Node 22.22.1/npm 9.2.0.
- GCC system headers, including `errno.h` and `sqlite3ext.h`, are unavailable
  because `/usr/include` is not exposed in the command sandbox. The package
  database is also not exposed; installed Podman version cannot be newly
  established there. Its executable is present but was never invoked.
  QEMU/virsh/Clang/sqlite3 CLI were not found on PATH.
- `findmnt -T /home/luser/synai` reports a sandbox ext4 bind view,
  `rw,nosuid,nodev,relatime`, not qualified project-quota storage.

No services installed, privileges/identities/capabilities granted, workspace
permissions changed, host storage altered, real quota syscall issued, container
executed, or production Broker adapter activated.

## Implemented repairs and evidence boundaries

### Snapshot/import/export

- Case-folded files, ancestors and directory aliases are rejected in either
  manifest order. Export also rejects colliding empty directories.
- Input immutability and metadata synchronization precede workspace rename.
  Publication remains private Broker namespace visibility, not durable task
  readiness. Final sync/cleanup failure retains uncertain/quarantined ownership;
  it does not manufacture an absent workspace or remove evidence.
- Finalization checks the import deadline. Preparation runs on existing owned
  authority workers; descriptors remain held through physical completion.
  Fresh lease/deadline validation precedes ready-state recording.
- Combined additions/deletions obey Core's 500-entry acceptance ceiling.
- Fsync tests identify exact post-metadata, post-workspace-rename and
  post-staging-removal boundaries, including restart quarantine.
- Every exceptional lease-monitor exit cancels and joins its exact operation,
  including repeated cancellation and cleanup errors. Cleanup failures attach
  bounded sanitized type/code notes while retaining the original exception.
  Failed/cancelled result recording atomically fences preparing/ready tasks and
  quarantines their slots without rewinding concurrent lifecycle transitions.
- A quota-injection fixture now retains its original inode so immediate inode
  reuse cannot turn its intended wrong-project injection into a false pass.

### SQLite VFS and owner

Actual bounded `pwrite` error/rollback/crash cases were added for DELETE and WAL
using an owned child `RLIMIT_FSIZE`. Twenty tests passed against the retained
October 14 VFS binary before the C probe changed. This does **not** verify
changed native source.

Separate review identified SHM allocation-pressure SIGBUS risk independent of
same-UID truncation. Source now allocates each mapping's backing blocks under the
growth lock and latches unresolved unlock failures. The probe checks allocation
before mapped writes. **IMPLEMENTED_UNTESTED:** current-source C compilation,
sanitizers/analyzer and allocation/unlock/fsync fault injection cannot run with
masked headers. Both extensions must be rebuilt; the probe arity changed.

Retained extension SHA-256:
`d7f4d4c9db5b06082551cdfceba7f62c9cdcf74c1d8974661dc6240f313922c5`;
retained probe SHA-256:
`a53e47385e82897a573f71e94ebc96801c064d482b887f449efc3951dac2ea3a`.
Neither is a newly built artifact.

Seven behavioral owner feasibility tests use production schema/history and the existing
VFS's loading SQLite engine. They establish selected compatibility prerequisites,
not a protected owner or complete IPC service. A synthetic 60,000-slot example
was withdrawn after review because valid configuration bounds slots to four.
Growing historical records and opaque value admission still need bounded
domain-response contracts, and policy identity must be separated from physical
registry owner identity/sealing. No competing partial authority was installed.
See [the prototype assessment](../../../prototypes/sqlite-dirfd-vfs/README.md).

### Test infrastructure

Rust protocol fixtures now use a short disposable prefix: the prior prefix
exceeded Unix socket path length when using the trusted repository temp base.
Captured refusal was `cannot form socket address: File name too long`,
exit 2. Startup exceptions retain already bounded child diagnostics after exact
cleanup instead of obscuring the refusal.

Owned loopback HTTP fixture clients no longer inherit ambient proxy routing.
The Client Agent test scopes `NO_PROXY` to localhost for its real CLI requests;
the environment is restored afterward. Browser tests passed with the same
loopback-only environment. Production HTTP clients, network policy, seccomp and
Bubblewrap were not changed or bypassed.

[CI](../../../.github/workflows/ci.yml) adds pinned Rust 1.99.0, an explicit SQLite
3.45.1 header/runtime version gate on Ubuntu 24.04, debug/release tests/builds for
all four crates, fmt, warnings-denied Clippy, forced C builds, GCC analysis,
ASan/UBSan and owner tests with project dependencies. Runner package versions are
recorded, not falsely described as immutable. No new workflow run was triggered
or remotely verified; the recipe is source-reviewed only.

## Executed verification

Commands below are newly executed, not historical acceptance. Python fixture
commands use `PYTHONDONTWRITEBYTECODE=1` and `-B`; Broker/protocol fixtures use
validated `TMPDIR=/home/luser/synai`. Core/history fixtures use default `/tmp`
because data under the source tree is deliberately forbidden.

| Command / selector | Current-session result |
| --- | --- |
| `.venv/bin/python -B -m pip check` and declared dependency imports | Passed |
| `TMPDIR=/home/luser/synai ... -m unittest discover -s tests -p test_broker_safety_transitions.py -v` | **23 passed**, no failures/errors/skips, 37.396s; historical safety baseline was rerun |
| `... -m unittest test_broker_prepare_workers test_broker.SnapshotStagingTests` plus both final-sync selectors | **26 passed**, 15.518s at the first integrated repair checkpoint |
| `... -m unittest discover -s prototypes/sqlite-dirfd-vfs -p test_owner.py -v` | Earlier **8 passed**, 1.051s; final **7 passed**, 1.044s after removing a source-string assertion and making the fixture base portable |
| `make -C prototypes/sqlite-dirfd-vfs PYTHON=... test` / expanded old-binary suite | 19 baseline / 20 expanded passed; retained old binaries, not changed-C verification |
| `make -C prototypes/sqlite-dirfd-vfs -B PYTHON=... test` | **BLOCKED**, missing `sqlite3ext.h`; no retry via alternate paths |
| Four `cargo ... --locked --offline --manifest-path prototypes/<crate>/Cargo.toml` build/debug/release/fmt/clippy gates | All builds, fmt and Clippy passed |
| ABI `test --lib`, `test --release --lib`, `test --doc` | 25 / 25 / 15 passed |
| ABI full `cargo test` / header integration | 25 units passed, C integration failed: `errno.h`, `stdint.h`, `limits.h` absent |
| Native `test --lib`, `test --release --lib`, `test --doc` | 58 each: 54 passed, 4 root-owned inventory fixture failures in each profile; 8 doctests passed |
| Fixture `test --lib`, `test --release --lib`, `test --doc` | 21 / 21 / 0 passed |
| Protocol library/release/docs | 0 standalone tests; goldens exercised by Python protocol suite |
| ABI `--test transport_link`; native `--test production_boundary` debug/release | 1 / 1 / 1 passed; link-only/refusal, no quota syscall |
| `cd web && npm run typecheck && npm test && npm run build` | Passed; 10 component tests |
| `CI=1 npm run test:e2e && CI=1 npm run test:e2e:integration` | First browser setup blocked (loopback/proxy readiness, port 4179 reported in use); no assertions; integration command not reached |
| `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost CI=1 npm run test:e2e`, then `npm run test:e2e:integration` with that environment | **3 + 3 passed**, 8.3s / 35.9s, no failures/skips; Vite/Chromium and local FastAPI integration actually executed |
| `... -m pip wheel --no-build-isolation --no-deps . -w /tmp/synai-phase13-wheel` | Passed after missing venv build dependency restored |
| Wheel ZIP/metadata inspection | 75 entries; retired TUI/editor/host/launcher absent; no Textual; only three supported scripts |
| In-memory `compile(...)` over source/tests/prototype Python | 112 sources compiled at repair checkpoint, no bytecode writes |
| `git diff --check` | Passed at checkpoints |

Full discovery was attempted, not represented as passing:

1. Global trusted repository TMPDIR: **766 run, 38 failures, 139 errors,
   4 skipped**, 202.596s. Most errors were intentional Core/history
   source-overlap refusals, not production bugs. One inode-reuse fixture failure
   was repaired; network/protocol setup failures were separately investigated.
2. All non-Broker modules plus Core Broker-authority tests with default TMPDIR:
   **494 run, 21 failures, 4 skipped**, 25.134s. Failures were Client Agent
   proxy HTTP 502 plus protocol fixture startup; no errors.
3. All other Broker modules with trusted TMPDIR: **280 run, 2 failures**,
   203.906s. Failures: real-Uvicorn loopback test HTTP 502 and the subsequently
   repaired inode-reuse fixture. No errors/skips.
4. Protocol trusted-prefix investigation: 52 run, 20 startup failures; exact
   diagnostic captured and short-prefix/diagnostic repair added.

Final repaired regression results are recorded in the completion addendum.
No failed invocation is erased by a later successful subset. Initial unittest
module-selector attempts also exposed missing `PYTHONPATH=tests`; corrected
selectors/discovery were used rather than changing application imports.

Four optional integrations remain skipped: disposable Agent container, Core
container isolation, container memory identity, and configured live Ollama.
Expected injected errors, Starlette deprecation and asyncio slow-task messages
are not live acceptance. A SQLite ResourceWarning and Python 3.14
shield-cancellation diagnostics were observed in earlier runs; no claim of a
warning-clean full suite is made.

## Phase inventory and completion classification

This inventory is not another A.5 matrix. The original
[13-row matrix](../../security/phase-13f-a5-acceptance.md) remains authoritative.

| Documented milestone | Classification / remaining acceptance |
| --- | --- |
| Architecture baseline / former 13A | Design/history inspected; no new implementation authority inferred |
| [13B](../../milestones/phase-13/phase-13b-web.md) | COMPLETE_VERIFIED for current offline authentication, bounded metadata, ownership/coordinator tests; production deployment not qualified |
| [13C](../../milestones/phase-13/phase-13c-distributed.md) | COMPLETE_VERIFIED for current offline identities, pairing/auth separation, immutable snapshots and adapter tests |
| [13D](../../milestones/phase-13/phase-13d-web-chat.md) | COMPLETE_VERIFIED for tested API/components/typecheck/build and six browser tests; LIVE_EVIDENCE_REQUIRED for configured Ollama |
| [13E](../../milestones/phase-13/phase-13e-client-agent.md) | COMPLETE_VERIFIED for tested private state/binding/consent and actual local pairing/presence/upload/restart/revocation; deployed client/server qualification not inferred |
| [13F-0](../../milestones/phase-13/phase-13f-0-cleanup.md) | COMPLETE_VERIFIED source/wheel retirement, installed-wheel app-factory health/readiness/login and client parser help; production service launch not qualified |
| [13F-A/A.1](../../milestones/phase-13/phase-13f-a-sandbox-broker.md) | Restricted source/contract regressions present; LIVE_EVIDENCE_REQUIRED for runtime/security acceptance |
| [13F-A.2](../../security/phase-13f-a2-qualification.md) | Historical qualification package remains NOT READY; exact identity/storage/runtime acceptance requires external approval |
| A.5 safety/lifetime/R1–R6/native continuations | Deterministic corrections retested where environment permits; native root-owned loader fixtures and current-C gates BLOCKED |
| A.5 complete engineering/acceptance | IMPLEMENTED_UNTESTED C repairs; OFFLINE_VERIFIED, not activated, protected-owner domain IPC and crash-surviving supervisor (see addendum below; earlier status was IMPLEMENTATION_MISSING); LIVE_EVIDENCE_REQUIRED / EXTERNAL_APPROVAL_REQUIRED for owner UID/custody, cgroup containment and all live rows |
| F-B, G, H and unspecified future features | Not authorized implementation; retain task execution/patch application disabled |

## Independent review and unresolved gates

Separate `SynAI Security Reviewer` invocations examined source, tests, call sites,
VFS memory/locking and owner/CI claims. They did not execute tests or establish
independent model identity, actual UID isolation or VM acceptance.

Review prompted correction of publication-test boundaries, artifact cardinality,
deadline/physical worker ownership, unsupported owner claims, missing owner CI,
and SHM allocation/growth-lock error handling. Review opinions cannot close the
changed-C compilation, failure-injection or memory-safety gate.

The final separate, bounded error-surface source review found no high-confidence
new issue in the monitor's sanitized diagnostic notes/exact joins or the VFS's
sticky failed-unlock handling. It did not independently execute tests or
establish model identity. Its suggested Broker negatives were added: real logger
failure, joined-operation failure, non-BrokerError containment and repeated
cancellation during failing containment. Native repeated-unmapping failure
remains unverified; reachable cleanup is not proof of successful release.
An earlier terminal-review attempt was incomplete because its prompt
accidentally prohibited reads; it was never counted as a clean review.
Resuming that synchronous agent was unsupported by the tool, not a permission
denial. The narrower new error-surface review permitted read-only tools.

Remaining blockers:

- Missing independently supplied exact VM/boot/image/device/operations/resource/
  supervision/recovery approval; Campaign 1 P1A/P1B evidence gaps preserved.
- Protected owner identity, ancestry/ACL/mount custody, Broker/task denial,
  complete bounded domain IPC and compatibility/persistence contract absent.
  Hostile same-UID registry replacement/truncation remains HIGH; no adapter.
- Native inventory loader requires root-owned deployment ancestry. The sandbox
  presents `/` and `/home` as UID 1000; changing fixture TMPDIR cannot supply
  that authority. No bypass/identity change or production source substitution.
- Real filesystem UUID/project/mount/namespace acquisition, GETQUOTA/GETINFO
  qualification and empirical byte/inode/write denial/reserve accounting absent.
- Crash-surviving exact process-instance supervisor/descriptor ownership and
  independent physical completion across restart/reboot absent.
- Podman 5.7.0 historical manuals do not establish created-never-started copy,
  pre-start rootfs continuity, full writable-domain charging or exact containment.
  No installed source or real runtime experiment newly qualifies them.
- Current C build/probe/sanitizer/analyzer and allocation/unlock/fsync failure
  injection blocked by unavailable sandbox headers. Source repairs are not
  memory-safety or durability acceptance.
- Earlier loopback proxy failures were fixture environment failures, not
  permission denials; the corrected direct fixture runs passed. Browser logs
  still contain Vite disconnect/proxy warnings and two ASGI disconnect
  tracebacks; assertions passed, but warning-clean execution is not claimed.

Storage policy unchanged: 7.5 GiB hard entitlements, 8 GiB continuous reserve,
256 MiB allowance, 15.75 GiB initially available, 241,664 required available
inodes, 128 GiB future planning ceiling.

**GO/NO-GO:** isolated-VM acceptance **NO-GO**; production Broker **NO-GO**;
subsequent task-execution/patch milestones **NO-GO**. Continuing bounded Class A
repair and verification is permitted when its missing environment prerequisites
are restored; it never supplies VM or production approval.

## Final Class A completion addendum

Engineering/test/CI checkpoint:
`00d02300b6d292b58ac9fc31dc2b24b68343871c`, on local `main`, parent
`e145c319aa3a4aca8c345699a958a1decf674641`. The subsequent documentation-only
handoff commit records this report; its exact HEAD is provided in the final
handoff. No push was performed. Initially clean checkout; no user changes were
discarded. Sixteen task files are in the engineering checkpoint; generated
frontend caches are restored and old ignored native extensions preserved.

Final full discovery used the standard unittest loader/runner with two fixture
groups: default temp storage for Core/history, trusted repository temp storage
for Broker/protocol. It changes neither application guards nor test selections.
The session-only runner is retained with the evidence:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests:. .venv/bin/python -B \
  /home/luser/.copilot/session-state/4e39da9b-bf1f-4e6c-b9f6-1ed5d06e54e1/files/phase13/run_discovery.py
```

**780 run: 776 passed, 4 optional skips, no failures/errors, 276.014s.**
After collection, two diagnostic negatives were added without changing Broker
source; the final prepare module ran **12/12 passed**, 29.688s (ten overlap the
full run). Final discovery counts **782 cases**: the verified union is
**778 passed + 4 skipped**, not 780 + 12 distinct tests. Two final-sync tests
were also rerun after explicitly closing their restarted registry fixture:
**2/2 passed**, 4.019s.

```sh
TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests \
  .venv/bin/python -B -m unittest test_broker_prepare_workers -v
TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests \
  .venv/bin/python -B -m unittest \
  test_broker.BrokerServiceTests.test_final_import_sync_failure_never_records_ready_and_quarantines \
  test_broker.BrokerServiceTests.test_final_import_cleanup_sync_failure_never_records_ready_and_quarantines -v
```

Earlier final split runs are retained: non-Broker **442 run, 1 failure,
4 skipped**, 23.007s; Broker **285 run, 1 failure**, 219.484s; protocol
**53 passed**, 29.020s. The two HTTP failures were resolved by fixture-only
loopback proxy exclusions before the passing complete union. The first
session-runner invocation also lacked the source package import path:
**608 run, 26 import errors, 4 skips**, 164.447s. Explicit source/test import
paths fixed the harness; this was not a sandbox denial or application repair.

All four Rust crates used the existing Cargo binary and these exact action
selectors, with their separate manifests:

```sh
for crate in quota-inspector-abi quota-inspector-native quota-inspector quota-inspector-protocol; do
  manifest="prototypes/$crate/Cargo.toml"
  for action in 'test --lib' 'test --doc' build 'build --release' 'test --release --lib'; do
    /home/luser/.cargo/bin/cargo $action --locked --offline --manifest-path "$manifest"
  done
  /home/luser/.cargo/bin/cargo fmt --manifest-path "$manifest" --check
  /home/luser/.cargo/bin/cargo clippy --locked --offline --all-targets --manifest-path "$manifest" -- -D warnings
done
/home/luser/.cargo/bin/cargo test --locked --offline --manifest-path prototypes/quota-inspector-abi/Cargo.toml --test transport_link
/home/luser/.cargo/bin/cargo test --locked --offline --manifest-path prototypes/quota-inspector-native/Cargo.toml --test production_boundary
/home/luser/.cargo/bin/cargo test --locked --offline --release --manifest-path prototypes/quota-inspector-native/Cargo.toml --test production_boundary
```

The result table above remains authoritative for these commands: native
root-ancestry failures and the missing installed-header integration are **not**
converted to skips or passes. Current C source/probe remains uncompiled.
This is not an all-mandatory-tests-passed claim.

Final Python compilation covers **112 source/test/prototype files**, without
bytecode writes; source/staged whitespace checks pass. Final-source wheel
rebuild also passed:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pip wheel \
  --no-build-isolation --no-deps . -w /tmp/synai-phase13-wheel-final
```

Wheel SHA-256:
`61f9b98de6a2303f7ec21e1a547703ced6c9b232716a38df6686a5a6a7108a6a`.
It has 75 entries and its Broker app/snapshot bytes match the engineering
checkpoint; only `synai-web`, `synai-client`, `synai-broker` console scripts.
The earlier wheel predates the final worker repairs and is not the final source
artifact. Neither wheel is a production deployment approval.

An initial installed-wheel smoke incorrectly assumed `synai-web --help` was a
parser-only operation. That entrypoint does not parse argv and the child
attempted default startup, exited 3, and was reaped. Its captured stderr was not
printed/retained; no root cause or successful readiness is inferred. The probe
is not accepted and default startup was not retried. Subsequent smoke must use
explicit owned fixture configuration, never default production configuration.

The corrected **explicitly owned installed-wheel smoke passed**, exit 0 in
2.474s:

```sh
time .venv/bin/python -I -B /tmp/synai-phase13-installed-wheel-smoke.py \
  /tmp/synai-phase13-wheel-final/synai-0.3.0-py3-none-any.whl
```

It used a local `--no-index --no-deps --no-compile --target` installation and
isolated imports; installed Web/Broker/snapshot files matched the wheel bytes.
Client parser help exited 0 without changing the preexisting owned HOME
inventory. Neither Web nor Broker has a parser-help path, so their mains were
not invoked by this corrected probe. The Web **app-factory fixture** used
explicit owned data/auth/config, an injected unavailable provider, no inference
or Broker control and loopback port 50401. Health/readiness/login returned 200;
authenticated status, CSRF token and HttpOnly cookie were verified with
credentials redacted. Exact owned child PID 29 was terminated and joined;
logged graceful lifespan shutdown plus Uvicorn's SIGTERM re-raise explains exit
-15. This is ordinary owned-child fixture evidence, not blocked-kernel
completion, production CLI launch or Broker isolation acceptance.

Two earlier corrected-harness failures are retained: an erroneous empty-HOME
assumption and an erroneous zero-exit-after-SIGTERM assumption. They are not
accepted runs. Owned install/data/home were removed after confirmed join.
Successful and failed smoke logs plus the runnable helper are copied into
session evidence; original scratch artifacts can be cleaned without losing
those records.

Retained evidence is under
`/home/luser/.copilot/session-state/4e39da9b-bf1f-4e6c-b9f6-1ed5d06e54e1/files/phase13/`.
It includes complete-discovery/focused/failed-attempt logs, Rust output, final
wheel, installed-wheel smoke logs/helper and browser `.last-run.json` status records. Browser console diagnostics
remain in the agent's tool output, not separate retained stdout files; status
records alone do not prove diagnostic cleanliness. The Campaign 1 raw-evidence
gap remains wholly separate and unresolved.

The goal is **partially achieved, not Phase 13 complete**. Mandatory missing
implementation, current-native validation, independent qualification and all
VM/kernel/runtime gates remain as listed above and in the original 13-row
matrix. No approval or successful production execution was manufactured.

## Owner IPC and crash-surviving supervision addendum (2026-11-28)

The previous draft left two Class A workstreams as IMPLEMENTATION_MISSING.
That draft was rejected, and this continuation implements both as non-activated
components:

- [`registry_owner.py`](../../../synai/broker/registry_owner.py) with
  [tests](../../../tests/test_broker_registry_owner.py), 27 tests.
- [`supervision.py`](../../../synai/broker/supervision.py) with
  [tests](../../../tests/test_broker_supervision.py), 21 tests.

Two existing files were also changed:
- `registry.py`: storage-owner custody split, and a domain method moved out of
  `app.py`.
- `app.py`: now delegates to that domain method.

Design, scope limits and review dispositions are in the
[A.5 section](../../security/phase-13f-a5-acceptance.md#protected-registry-owner-ipc-and-crash-surviving-supervision-class-a).

Newly executed, in this session:

| Command (repository root) | Result |
| --- | --- |
| `TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m unittest tests.test_broker_supervision tests.test_broker_registry_owner` | 48 passed, 3 consecutive runs |
| Same modules with `~/.pyenv/versions/3.12.11/bin/python`, `PYTHONPATH=.` | 37 passed (before review additions). The 3.13.5 pyenv lacks `cryptography`: an environment import error, not counted |
| `... -m unittest tests.test_broker tests.test_broker_safety_transitions tests.test_broker_registry_recovery tests.test_broker_authority_lifetimes tests.test_broker_filesystem tests.test_broker_existing_file_quota tests.test_broker_registry_owner tests.test_broker_supervision` | 279 passed. The safety-transition baseline is included |
| `TMPDIR=/home/luser/synai PYTHONPATH=tests:. ... -m unittest test_broker_prepare_workers test_broker_cli_lifecycle test_broker_mtls test_broker_runtime_storage` | 54 passed |
| `PYTHONPATH=tests:. ... -m unittest test_broker_authority` (default `/tmp`) | 3 passed |
| `... -m unittest discover -s prototypes/sqlite-dirfd-vfs -p test_owner.py` | 7 passed |
| `PYTHONPATH=tests .venv/bin/python -B <session>/files/phase13/run_discovery.py` (grouped full discovery) | **828 run, OK, 4 optional skips**, 289.8 s |
| Targeted source mutations, each restored afterwards | Every listed security check, when removed, fails at least one test |

A `SynAI Security Reviewer` reviewed the changes in two rounds: an initial
review and a re-review of the repairs.

- **Findings:** no critical/high issues. The first round reported 4 medium and
  6 low findings. The re-review found 1 medium and 3 low issues introduced by
  the repairs.
- **Repairs:** all fixable findings were repaired and covered by regression
  tests.
- **Accepted limitations:** descendant escape without cgroup v2, the
  Broker-supplied clock, same-UID journal/lock tampering and handshake denial
  of service, and journal growth without compaction.
- **Independence:** the reviewer ran no commands and is the same model family,
  so this is not independent acceptance.

GO/NO-GO is unchanged: isolated-VM **NO-GO** (no manifest); production
Broker **NO-GO**; owner and supervisor activation **NO-GO** until OS identity,
custody, cgroup and VM evidence exist.

Final-code rerun after re-review repairs (this session): the grouped full discovery ran 830 tests, OK, 4 skipped, in 291.6s. The focused `test_broker_supervision`, `test_broker_registry_owner` and `test_broker_safety_transitions` modules ran 71 tests, OK; this includes the 23-test safety-transition baseline, which was rerun.

## CI reconciliation and pinned-VFS owner addendum (2026-11-28)

### GitHub Actions run 46095600898 (applies only to `1c87b0e`)

The run was inspected through the GitHub API. The agent did not execute it.

- Trigger: push of `1c87b0eb553fcc083ed07fa4f7fe0ffd19c5d1d5`.
- Workflow: `.github/workflows/ci.yml`.
- Attempt 1, created 2026-11-28T01:56:39Z, concluded success.

| Job | Job ID | Runner | Conclusion |
| --- | --- | --- | --- |
| tests (3.12) | 140826101244 | ubuntu-latest | success |
| tests (3.13) | 140826100938 | ubuntu-latest | success |
| tests (3.14) | 140826101121 | ubuntu-latest | success |
| deterministic-native | 140826101160 | ubuntu-24.04 | success |

**What the `deterministic-native` job exercised at `1c87b0e`**, with every step
succeeding:

- A dependency check with SQLite 3.45.1 and development headers.
- Rust 1.99.0 for the `abi`, `native`, `quota-inspector` and `protocol` crates:
  `cargo test` (debug and release), builds, `fmt --check` and
  `clippy -D warnings`.
- `make -B test`: a forced current-source build of `dirfd_vfs.so` and
  `test_probe.so`, plus `test_dirfd_vfs.py`. This includes the native
  allocation probe and the SHM `fallocate`/terminal-unlock repairs.
- `test_owner.py` in a venv built from `/usr/bin/python3`.
- `gcc -fanalyzer -Werror` on `dirfd_vfs.c` and `test_probe.c`.
- An ASan/UBSan rebuild plus `test_dirfd_vfs.py`.

The three Python jobs ran `pip install -e .` and `unittest discover -s tests -v`.

**What the run does not show.**
- Job logs return HTTP 403 (admin rights required), so per-test counts and
  CI-side skips cannot be observed; only step conclusions are visible.
- It does not cover the allocation, unlock, `munmap` or fsync fault injection,
  which did not exist at `1c87b0e`.

**How the run relates to local results.**
- It changes the earlier "current-source native build/analyzer/sanitizer
  BLOCKED" status for `1c87b0e`'s C sources to CI-executed. The local blocker
  remains: there is no `/usr/include`.
- The local Python skips (4 opt-in container/Ollama tests) belong to the local
  grouped-discovery command and environment.
- The four local Rust `InventoryAuthorityUnavailable` failures belong to the
  local sandbox, where the ancestry is not root-owned. The success of CI's
  Rust step is not evidence about those local failures, and vice versa.

### This continuation (local commit `d94bd60`)

Implementation, the fault-case table and the review are in the
[A.5 section](../../security/phase-13f-a5-acceptance.md#pinned-vfs-inside-the-owner-and-native-fault-coverage-class-a).
Campaign 1 Stage A's first missing prerequisite is recorded under the A.5
incident note.

Newly executed against `d94bd6093fb3424ce3e9f245f9ceeb5222e4d558`, or against a
working tree identical to it. Environment: Ubuntu 26.04, `.venv/bin/python`
3.14.4, SQLite 3.46.1, Bubblewrap.

| Command (repository root) | Result |
| --- | --- |
| `TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m unittest tests.test_broker_registry_owner_vfs` | 11 passed; the child process ran 3 of them on the retained Oct 14 `.so` |
| `... -m unittest tests.test_broker_registry_owner tests.test_broker_registry_owner_vfs tests.test_broker_supervision tests.test_broker_safety_transitions` | 82 passed, including a rerun of the 23-test baseline |
| `env -u TMPDIR PYTHONPATH=tests .venv/bin/python -B <session>/files/phase13/run_discovery.py` | **841 run, OK, 4 opt-in skips**, 289.7 s (log `discovery-d94bd60.log`) |
| `... -m unittest discover -s prototypes/sqlite-dirfd-vfs -p test_dirfd_vfs_faults.py` | 8 skipped (no fault build); fails at class setup when `SYNAI_REQUIRE_DIRFD_VFS=1`, as designed |
| Mutation: load the unsealed source instead of the memfd | Child test fails; the source was restored |
| `git diff --check`; AST parse of changed Python; YAML parse of `ci.yml` | passed |

**A rejected run.** An earlier grouped discovery, before the memfd repair,
inherited `TMPDIR=/home/luser/synai` for its default group. Its result (839 run,
16 failures, 139 errors) comes from the source-tree storage guard in non-Broker
modules. It is a harness invocation error and does not count. Its log is kept as
`discovery-vfs-owner-inherited-tmpdir-FAILED.log`. The correctly invoked rerun
before the repair gave 839 run, OK, 4 skipped.

**Still requires a push.**
- The first compilation of the changed `dirfd_vfs.c` and of `test_faults.c`.
- The native fault probe and the SQL fault suite.
- The analyzer and ASan/UBSan runs over both.
- The owner-VFS tests against a freshly built `.so`.
- The Python 3.12 and 3.13 matrix for the new modules.
- A Rust rerun at the new SHA.

None of these is claimed until a CI run of `d94bd60` or later is observed.

GO/NO-GO is unchanged:
- Isolated VM: **NO-GO** (no manifest; Campaign 1 Stage A is unaccepted).
- Production Broker and registry activation: **NO-GO**.
- Continuing authorized offline work: **GO**.

## Latest CI reconciliation — run 46099909816 (2026-11-28)

The GitHub API and authenticated job logs were independently inspected. This
push run tested `6ffffa5c5e362602dc1faf8f827092b9e514aa3f`, attempt 1,
and completed successfully; it was not run by this session.

| Job | Job ID | Logged results |
| --- | --- | --- |
| Python 3.12 | 140839769757 | 841 run, 810 passed, 31 skipped |
| Python 3.13 | 140839769723 | 841 run, 810 passed, 31 skipped |
| Python 3.14 | 140839769669 | 841 run, 810 passed, 31 skipped |
| deterministic-native | 140839769515 | Current-source VFS 20/20; fault suite 8/8; owner prerequisites 7/7; pinned-VFS owner module 11/11; ASan/UBSan VFS 20/20 and faults 8/8 |

The native job also completed the debug/release Rust tests and builds, fmt,
Clippy and GCC analyzer steps. The pinned owner test used the freshly built
extension with `SYNAI_REQUIRE_DIRFD_VFS=1`. Thus the `d94bd60` native repairs
and test-only fault injections now have CI evidence; the older local missing
header and old-binary observations remain historical, not current CI status.
ASan ran with leak detection disabled. Injected failures are not real kernel
quota exhaustion, and this result does not qualify the owner process or host.

All three Python job logs show the same 31 skips:

- 25 Rust fixture-harness/Python protocol integration tests and one non-test
  native-library/Python compatibility test: the Python jobs did not build
  their Rust executables.
- One pinned-VFS child-process owner test: the Python jobs did not build the
  VFS. The separate native job explicitly required and passed the owner module.
- Four opt-in integrations: disposable Agent container, disposable Core
  container isolation, configured service-image memory identity, and a
  configured live Ollama instance. None demonstrates actual host execution.

The Rust unit/integration builds in the native job do not by themselves run
the 26 skipped Python-to-Rust compatibility cases. The new CI step in this
checkout explicitly checks their build prerequisites, requires at least 26
tests and fails on skips in the native job; it has not yet run on GitHub.
Fixture execution is not live quota or sandbox evidence.

**GO/NO-GO:** CI-only native testing is **GO**; the actual host sandbox,
registry-owner identity/custody and production Broker remain **NO-GO**.
The [single-host reassessment](../../milestones/phase-13/single-host-phase-13.md) defines a separate
proposed target without modifying the historical A.5 acceptance standard.

## Single-host offline work — 2026-11-28

This continuation began on clean `main` at
`6ffffa5c5e362602dc1faf8f827092b9e514aa3f`. No host configuration, container,
privilege, quota, service or production readiness gate was changed. A separate
source review found that an already-open snapshot adapter could index an
unmanifested file or use changed view bytes after validation, and that FIFO
substitution could block a read. Deterministic adversarial tests reproduced
these defects before the repair. The adapter now indexes captured,
manifest-verified bytes, refuses missing or altered view files at its entry
points, and uses nonblocking opens for the affected readers. This is not
same-UID storage isolation or host sandbox acceptance. A separate
directory-limit test initially failed because the captured index did not count
its root; it passed after the root was included in the bound.

Newly executed locally using Python 3.14.4:

| Command / selection | Result |
| --- | --- |
| `env -u TMPDIR ... .venv/bin/python -B -m unittest tests.test_web_distributed tests.test_repository_intelligence tests.test_context_engine tests.test_planner` | 109 passed, 2.300 s |
| Focused manifest-injection, view-replacement/removal, byte/directory-boundary, cancellation, FIFO and planner selectors | 6 passed, 0.190 s after synchronizing the FIFO fixtures and fixing the root-directory count |
| New cross-language CI step's prerequisite checks and unittest runner, with `TMPDIR=/home/luser/synai` and locally built Rust binaries | 26 passed, no skips, 27.751 s; fixture evidence only |
| Grouped full Python discovery, Core/general group | 449 run, 445 passed, 4 skipped, 26.038 s |
| Grouped full Python discovery, Broker/fixture group | 399 passed, no skips, 264.291 s |

The two discovery commands flattened
`unittest.defaultTestLoader.discover('tests')` and selected by test class
module, so each discovered test ran exactly once. The Broker group selected
`test_broker*` except `test_broker_authority`, plus
`test_quota_inspector_prototype`; the Core/general group selected the
complement. Both used `PYTHONPATH=tests`, `PYTHONDONTWRITEBYTECODE=1`, `-B`
and loopback-only `NO_PROXY`/`no_proxy`; the four container/Ollama opt-in
variables were unset. The Broker group used the revalidated trusted
`TMPDIR=/home/luser/synai`; the Core group unset `TMPDIR` because Core data
must remain outside the source tree. **Union: 848 run, 844 passed, four
optional integration skips.** The 26 compatibility tests are already
included in that union and are not additional passes. The Broker group ran
before the final snapshot-only directory-count correction; its selected
modules do not exercise the snapshot index. The Core group was rerun after
that correction. An earlier Core run overlapped the Broker group.

Workflow YAML parsed, relative documentation links resolved and the
historical A.5 matrix still has 13 rows. No new GitHub workflow has run on
these changes. The test-only planner exercise supplied captured snapshot
context to a fake provider with no tools or task execution; it does not
establish a working autonomous task.

### Snapshot hardening follow-up

A follow-up source review identified replacement of the view with the same
bytes, direct access after expiry, mutable returned index records, omitted
approved environment templates, and insufficient bounds/cancellation during
syntax capture. Adversarial tests reproduced the issues. The adapter now pins
and rechecks the verified view directory, rechecks snapshot availability
(including active-task retention), copies query records, includes approved
templates and reports a 200,000-token syntax budget and incomplete scans.
Explicit close/context-manager support releases its descriptor.

A subsequent focused review identified record-memory amplification, excluded
expired-but-retained snapshots in logical admission accounting, intermediate
directory replacement, a view-publication/expiry race, unparsed uppercase
Python files and unstructured errors for missing committed objects. Seven
focused tests first reproduced the directory, missing-object, syntax and
retention cases (six selectors had five failures and one error; the storage
selector also failed). The staging and publication/expiry gaps were identified
by source review, not reproduced here. Repairs
added aggregate 20,000-record / 8,388,608-string-character budgets and a
512-character identifier limit, count available retained snapshots, recheck
the entire directory chain, parse and budget uppercase Python consistently,
and report missing committed objects as `snapshot_integrity_error`/410. Exact
record-count, character and identifier boundaries are tested. The reviewed
memory attack is bounded by these indexing budgets, not by a hard process
memory limit.

A subsequent comparison of admission and commit found the same retained-byte
undercount in the commit-time capacity query. An expanded regression first
failed because commit accepted the expired-but-task-retained snapshot's
unaccounted bytes; after repair it rejects at an eight-byte ceiling, leaves
the upload receiving, and succeeds at the exact 12-byte ceiling accounting
for retained, uploaded and commit-staging bytes. This is still logical
accounting, not a physical storage bound.

Remaining source-view/staging bytes are not fully charged, view staging can
remain after a crash, and expiry can race view publication. Those issues
remain open for a transactionally coordinated lifecycle and complete storage
accounting. The reviewing agent returned the findings but failed before a final
re-review; the later repairs have not received a fresh independent security
review, and separate-model identity was not established.

The syntax budget and cancellation/deadline checks are **not a hard
availability boundary**: `ast.parse`, individual tokenizer operations and
filesystem reads cannot be preempted by them. A supervised index/context worker
or equivalent hard bound, plus the storage/recovery repairs and independent
review, remains necessary before F-B exposes this adapter to untrusted task
inputs. The changes do not establish same-UID isolation.

Verification after the first follow-up and before the subsequent repairs:

| Command / selection | Result |
| --- | --- |
| `.venv/bin/python -B -m unittest -v tests.test_web_distributed tests.test_repository_intelligence`, default `TMPDIR` and loopback `NO_PROXY` | 51 passed, Python 3.14.4 |
| `.venv/bin/python -B -m unittest -v tests.test_context_engine tests.test_planner`, same environment | 66 passed, Python 3.14.4 |
| `PYENV_VERSION=3.12.11 python3.12 -B -m unittest tests.test_web_distributed tests.test_repository_intelligence tests.test_context_engine tests.test_planner`, same environment | 117 passed, Python 3.12.11 |
| `PYENV_VERSION=3.13.5 python3.13 -B -m unittest tests.test_repository_intelligence`, same environment | 22 passed, Python 3.13.5 |
| Grouped full Python discovery, Core/general group | 457 run, 453 passed, 4 opt-in skips, 27.936 s |
| Grouped full Python discovery, Broker/fixture group | 399 passed, no skips, 263.870 s |
| Same Core/general selection on `PYENV_VERSION=3.12.11 python3.12` | 457 run, 453 passed, 4 opt-in skips, 30.699 s |
| New CI cross-language no-skip gate, `TMPDIR=/home/luser/synai PYENV_VERSION=3.12.11 python3.12 -B` | 26 passed, no skips, 27.414 s |
| `npm --prefix web run typecheck` | passed |
| `npm --prefix web test` | 10 passed |
| `npm --prefix web run build` | passed |
| `CI=1 TMPDIR=/tmp/synai-browser.kQiiwiGf NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost npm --prefix web run test:e2e` | 3 skipped: Playwright Chromium unavailable; scratch directory removed |

The grouped discovery used the same disjoint selectors and fixture
environments described above: **856 run, 852 passed and four opt-in skips**.
The Python 3.12 Core selection and cross-language gate reran 483 of those
cases; they are not added to the union and do not establish live quota or
sandbox behavior.
The output included asyncio cancellation diagnostics and intentionally
injected cleanup/event-failure tracebacks; passing fixture assertions do not
establish physical process or host recovery.
The four focused commands also unset `TMPDIR`, set `PYTHONDONTWRITEBYTECODE=1`
and set `NO_PROXY` and `no_proxy` to `127.0.0.1,localhost`. The installed Python
3.13 environment lacks `cryptography`; the full snapshot module was not run
locally on that interpreter. The earlier CI run tested the baseline, not this
uncommitted follow-up, on all three versions. Python 3.12 grammar parsing of
all four changed modules, `.venv` dependency check, workflow YAML parsing,
changed-document relative links and preservation of the 13 original A.5 matrix
rows also passed. No live browser task, container or model service was run in
this continuation; the skipped browser suite is not browser evidence.

### Verification after the final review-driven repairs

The six focused selectors that previously failed or errored and the retained
storage selector passed after repair. Additional tests exercised exact
20,000-record, 8,388,608-character and 512-character identifier boundaries;
symlink, hardlink and replaced-ancestor races; and descriptor cleanup on
success and failure.

| Command / selection | Result |
| --- | --- |
| `.venv/bin/python -B -m unittest tests.test_web_distributed tests.test_repository_intelligence tests.test_context_engine tests.test_planner` | 126 passed, Python 3.14.4, 5.255 s |
| Same four modules with `PYENV_VERSION=3.12.11 python3.12` | 126 passed, Python 3.12.11, 6.186 s |
| `PYENV_VERSION=3.13.5 python3.13 -B -m unittest tests.test_repository_intelligence` | 23 passed |
| Grouped Core/general discovery, Python 3.14.4 | 466 run, 462 passed, 4 opt-in skips, 30.810 s |
| Grouped Core/general discovery, Python 3.12.11 | 466 run, 462 passed, 4 opt-in skips, 36.820 s |
| Grouped Broker/fixture discovery, Python 3.14.4 | 399 passed, no skips, 266.107 s |

These focused and Core commands used the default `TMPDIR`,
`PYTHONDONTWRITEBYTECODE=1` and loopback-only `NO_PROXY`/`no_proxy`; the grouped
commands also unset the four container/Ollama opt-ins. The earlier web checks
and 26-test cross-language gate above did not depend on these snapshot-only
repairs. The Broker group used the same trusted repository `TMPDIR` and
disjoint selectors described above. It started before the final
snapshot-only commit-accounting repair; its selected modules do not exercise
that code. The resulting union is **865 run, 861 passed and four opt-in
skips**; the Python 3.12 Core results overlap this union. Two initial
Core/group commands placed `env -u` options after assignments and exited 127
before running tests; the correctly ordered commands above passed.

### Interrupted snapshot-recovery continuation — 2026-11-28

The starting commit was `cf7e809`; the interrupted worktree was preserved.
The prior handoff reported an initially misplaced migration assertion and
passing eight-, 12-, eight- and 64-test selections, but their exact commands
and complete outputs could not be independently retrieved: the command sandbox
denied access to the prior session checkpoint. They are not counted as new
evidence below.

The continuation added v7-v9 metadata migrations, process-coordinated view
publication/expiry and upload admission, and durable root/descendant
ownership for new views, uploads and committed objects. Recovery adopts only
a complete verified view,
resumes exact-owned cleanup, or logs and retains ambiguous data. Unknown
upload/commit directories block new storage admission; known quarantined
uploads/objects keep their logical reservations. Legacy entries are not
silently adopted. Atomic publication uses the existing Linux libc/kernel
`renameat2(RENAME_NOREPLACE)` facility and refuses to publish if it is
unavailable; no new compiled component or host provisioning was added.
Cancellation while waiting for the lifecycle lock and repeated shutdown
cancellation while a cleanup thread is active are tested; the thread is
physically joined before ownership is released.

The following are **all test invocations in this continuation**, including
failed reproductions. In the first table, prepend the exact prefix
`env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest -v`;
expand each `D.name` argument to
`tests.test_web_distributed.DistributedFoundationTests.test_name` and each
`F.name` argument to `tests.test_web_foundation.WebFoundationTests.test_name`.
Comma-separated arguments were passed separately, in the order shown.
Columns are exit code, tests run, failures, errors and skips.

| Arguments after prefix | Exit / run / fail / error / skip |
| --- | --- |
| `D.snapshot_commit_preserves_unknown_upload_entries`, `D.snapshot_commit_preserves_unowned_destination`, `D.snapshot_upload_integrity_privacy_and_index_adapter`, `D.interrupted_upload_restart_concurrent_commit_and_referenced_retention` | 0 / 4 / 0 / 0 / 0 |
| `D.snapshot_commit_preserves_data_when_commit_result_is_uncertain` | 1 / 1 / 0 / 1 / 0 |
| `D.snapshot_commit_preserves_data_when_commit_result_is_uncertain`, `D.snapshot_commit_preserves_unowned_destination` | 0 / 2 / 0 / 0 / 0 |
| `D.source_view_recovery_does_not_publish_after_deadline`, `D.source_view_lock_wait_can_be_cancelled`, `D.expiry_preserves_replaced_expected_view_file`, `D.uncommitted_chunk_quarantine_allows_unrelated_uploads`, `D.unowned_legacy_view_does_not_block_restart` | 1 / 5 / 3 / 2 / 0 |
| `D.expiry_preserves_replaced_expected_view_file`, `D.unowned_legacy_view_does_not_block_restart` | 1 / 2 / 0 / 2 / 0 |
| `D.expiry_preserves_replaced_expected_view_file` | 1 / 1 / 1 / 0 / 0 |
| `F.shutdown_waits_for_snapshot_cleanup_before_releasing_ownership` | 1 / 1 / 1 / 0 / 0 |
| `D.source_view_lock_wait_can_be_cancelled`, `D.source_view_publication_serializes_expiry_across_processes`, `F.shutdown_waits_for_snapshot_cleanup_before_releasing_ownership` | 0 / 3 / 0 / 0 / 0 |
| `D.source_view_recovery_does_not_publish_after_deadline`, `D.expiry_preserves_replaced_expected_view_file`, `D.uncommitted_chunk_quarantine_allows_unrelated_uploads`, `D.unowned_legacy_view_does_not_block_restart`, `D.source_view_crash_recovery_removes_only_journaled_staging`, `D.source_view_cancellation_releases_owned_staging`, `D.snapshot_staging_schema_upgrade_preserves_existing_snapshots`, `D.snapshot_entry_schema_upgrade_preserves_v7_view_records` | 1 / 8 / 1 / 0 / 0 |
| `D.source_view_recovery_does_not_publish_after_deadline`, `D.source_view_crash_recovery_removes_only_journaled_staging`, `D.snapshot_open_rejects_view_replaced_after_verification`, `D.snapshot_staging_schema_upgrade_preserves_existing_snapshots`, `D.snapshot_entry_schema_upgrade_preserves_v7_view_records` | 0 / 5 / 0 / 0 / 0 |
| `D.source_view_preserved_when_publication_commit_is_uncertain`, `D.view_and_snapshot_directories_are_synced_bottom_up`, `D.source_view_recovery_preserves_replaced_expected_staging_file`, `D.expiry_preserves_replaced_expected_view_file` | 1 / 4 / 1 / 0 / 0 |
| `D.source_view_recovery_preserves_replaced_expected_staging_file` | 0 / 1 / 0 / 0 / 0 |
| `tests.test_web_distributed`, `tests.test_web_foundation` | 0 / 81 / 0 / 0 / 0 |
| `D.upload_begin_preserves_existing_directory_on_collision`, `D.snapshot_commit_preserves_replaced_expected_upload_file`, `D.expiry_preserves_replaced_expected_snapshot_object` | 1 / 3 / 2 / 1 / 0 |
| `D.upload_begin_preserves_existing_directory_on_collision`, `D.snapshot_commit_preserves_replaced_expected_upload_file`, `D.expiry_preserves_replaced_expected_snapshot_object`, `D.snapshot_upload_integrity_privacy_and_index_adapter`, `D.interrupted_upload_restart_concurrent_commit_and_referenced_retention` | 0 / 5 / 0 / 0 / 0 |
| `D.interrupted_snapshot_commit_quarantines_unowned_staging`, `D.quarantined_uploads_remain_reserved_for_capacity` | 1 / 2 / 2 / 0 / 0 |
| `D.interrupted_snapshot_commit_quarantines_unowned_staging`, `D.quarantined_uploads_remain_reserved_for_capacity`, `D.snapshot_commit_preserves_unowned_destination`, `D.upload_begin_preserves_existing_directory_on_collision`, `D.snapshot_commit_preserves_data_when_commit_result_is_uncertain`, `D.snapshot_storage_schema_upgrade_preserves_v8_entries` | 0 / 6 / 0 / 0 / 0 |
| `D.upload_begin_preserves_data_when_commit_result_is_uncertain`, `D.expiry_resumes_owned_cleanup_after_process_death`, `D.source_view_lock_wait_can_be_cancelled` | 0 / 3 / 0 / 0 / 0 |
| `D.source_view_publication_preserves_racing_empty_destination` | 1 / 1 / 1 / 0 / 0 |
| `D.source_view_publication_preserves_racing_empty_destination`, `D.snapshot_commit_preserves_racing_empty_destination`, `D.snapshot_publication_fails_closed_when_no_replace_is_unavailable`, `D.source_view_crash_recovery_removes_only_journaled_staging`, `D.snapshot_upload_integrity_privacy_and_index_adapter` | 0 / 5 / 0 / 0 / 0 |
| `D.source_view_not_published_if_deadline_passes_during_commit` | 1 / 1 / 1 / 0 / 0 |
| `D.source_view_not_published_if_deadline_passes_during_commit`, `D.source_view_recovery_does_not_publish_after_deadline`, `D.source_view_expiry_during_materialization_cleans_staging`, `D.source_view_publication_serializes_expiry_across_processes`, `D.source_view_preserved_when_publication_commit_is_uncertain` | 0 / 5 / 0 / 0 / 0 |
| `D.view_and_snapshot_directories_are_synced_bottom_up`, `D.view_sealing_does_not_follow_replaced_directory`, `D.snapshot_upload_integrity_privacy_and_index_adapter`, `D.source_view_crash_recovery_removes_only_journaled_staging`, `D.missing_owned_upload_file_is_not_recreated` | 0 / 5 / 0 / 0 / 0 |
| `D.snapshot_view_recovers_at_maximum_file_count` | 0 / 1 / 0 / 0 / 0 |
| `D.v7_interrupted_staging_without_entry_records_is_preserved`, `D.snapshot_staging_schema_upgrade_preserves_existing_snapshots`, `D.snapshot_entry_schema_upgrade_preserves_v7_view_records`, `D.snapshot_storage_schema_upgrade_preserves_v8_entries` | 0 / 4 / 0 / 0 / 0 |
| `D.source_view_recovery_preserves_expired_active_task_snapshot` | 0 / 1 / 0 / 0 / 0 |
| `D.concurrent_upload_admission_waits_for_staged_ownership` | 1 / 1 / 1 / 0 / 0 |
| `D.concurrent_upload_admission_waits_for_staged_ownership`, `D.upload_begin_preserves_existing_directory_on_collision`, `D.upload_begin_preserves_data_when_commit_result_is_uncertain`, `D.interrupted_upload_restart_concurrent_commit_and_referenced_retention`, `D.snapshot_commit_preserves_data_when_commit_result_is_uncertain` | 0 / 5 / 0 / 0 / 0 |
| `F.repeated_shutdown_cancellation_waits_for_physical_cleanup` | 1 / 1 / 1 / 0 / 0 |
| `F.repeated_shutdown_cancellation_waits_for_physical_cleanup`, `F.shutdown_waits_for_snapshot_cleanup_before_releasing_ownership`, `F.shutdown_closes_provider`, `D.concurrent_upload_admission_waits_for_staged_ownership` | 0 / 4 / 0 / 0 / 0 |
| `F.repeated_shutdown_cancellation_waits_for_physical_cleanup`, `F.shutdown_waits_for_snapshot_cleanup_before_releasing_ownership`, `F.shutdown_closes_provider` | 0 / 3 / 0 / 0 / 0; injected failure produced an asyncio shield diagnostic in the intermediate implementation |
| `F.repeated_shutdown_cancellation_waits_for_physical_cleanup`, `F.shutdown_waits_for_snapshot_cleanup_before_releasing_ownership`, `F.shutdown_closes_provider`, `D.concurrent_upload_admission_waits_for_staged_ownership` | 0 / 4 / 0 / 0 / 0; physical join uses `asyncio.wait` |

Two expiry reproductions initially used a timestamp before the fixture's
actual retention deadline; they were corrected and rerun. One later staging
test expected an empty file although its crash fixture had written one byte;
the expectation was corrected and the same-content replacement test passed.
The other failures above reproduced the named defects and were repaired.
The 500-file boundary case took 0.873 seconds on this sandbox's temporary
filesystem; it is not a home-host performance or hard-resource guarantee.

Additional complete commands, not using the abbreviated prefix:

| Command | Exit / run / fail / error / skip |
| --- | --- |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest tests.test_web_distributed tests.test_web_foundation tests.test_repository_intelligence tests.test_context_engine tests.test_planner tests.test_client_agent` | 0 / 180 / 0 / 0 / 0 |
| `env -u TMPDIR PYENV_VERSION=3.12.11 PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python3.12 -B -m unittest tests.test_web_distributed tests.test_web_foundation tests.test_repository_intelligence tests.test_context_engine tests.test_planner tests.test_client_agent` | 0 / 180 / 0 / 0 / 0 |
| `env -u TMPDIR -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE -u AGENT_CONTAINER_TESTS PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest discover -s tests -p 'test_web*.py'` | 0 / 110 / 0 / 0 / 3 |
| `env -u TMPDIR -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest -v tests.test_web_container_isolation tests.test_web_container_memory_identity tests.test_web_ollama_smoke` | 0 / 3 / 0 / 0 / 3 |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest tests.test_broker_authority` | 0 / 3 / 0 / 0 / 0 |
| `env -u TMPDIR -u AGENT_CONTAINER_TESTS -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest discover -s tests -p 'test_[!bq]*.py'` | 0 / 507 / 0 / 0 / 4 |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest -v tests.test_web_distributed.DistributedFoundationTests tests.test_web_foundation.WebFoundationTests -k snapshot -k source_view -k expiry -k schema -k upload -k quarantined -k shutdown` | 0 / 75 / 0 / 0 / 0 |
| `env -u TMPDIR -u AGENT_CONTAINER_TESTS -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest discover -s tests -p 'test_[!bq]*.py'` | 0 / 512 / 0 / 0 / 4; before upload-admission repair |
| `env -u TMPDIR PYENV_VERSION=3.12.11 PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python3.12 -B -m unittest tests.test_web_distributed tests.test_web_foundation tests.test_repository_intelligence tests.test_context_engine tests.test_planner tests.test_client_agent` | 0 / 191 / 0 / 0 / 0; before upload-admission repair |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest tests.test_web_distributed tests.test_web_foundation` | 0 / 98 / 0 / 0 / 0; before upload-admission repair |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest tests.test_web_distributed tests.test_web_foundation` | 0 / 99 / 0 / 0 / 0; before repeated-cancellation repair |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest tests.test_web_distributed tests.test_web_foundation` | **0 / 100 / 0 / 0 / 0**, final code |
| `env -u TMPDIR PYENV_VERSION=3.12.11 PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python3.12 -B -m unittest tests.test_web_distributed tests.test_web_foundation tests.test_repository_intelligence tests.test_context_engine tests.test_planner tests.test_client_agent` | **0 / 193 / 0 / 0 / 0**, final code |
| `env -u TMPDIR -u AGENT_CONTAINER_TESTS -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost .venv/bin/python -B -m unittest discover -s tests -p 'test_[!bq]*.py'` | **0 / 514 / 0 / 0 / 4**, final code |

The three web skips are the opt-in Core container, configured container-image
identity and configured live-Ollama tests; the broader discovery additionally
skips the opt-in Agent container fixture. Broker-prefixed and quota-prototype
modules were excluded from that discovery, except the separately selected
three Core-authority tests. The runs overlap and must not be added together.
They include expected injected-error logging and a Python 3.14 SQLite fixture
`ResourceWarning`; neither is live runtime evidence.
`.venv/bin/python --version` reported 3.14.4, `pip check` reported no broken
requirements, and `git diff --check` passed at the last pre-review checkpoint.

A separate focused reviewer returned eight findings that informed these
repairs, but its follow-up failed with a provider HTTP 422 refusal. Its
independent model identity was not established and no fresh independent
re-review of the final code is claimed. Local review also reproduced the
upload-admission and repeated-shutdown-cancellation races shown above.

### CI publication-sync regression at db3a51b — 2026-11-28

Started from clean `main` at `db3a51b82c489f4959b7ae5aa541f643bafe6492`,
equal to local `origin/main`. Public GitHub API metadata independently
confirmed [run 46160277665](https://github.com/bswiat1218/SynAI/actions/runs/46160277665)
used this SHA, failed all three Python matrix jobs, and passed
`deterministic-native`. The operator reported 916 tests, one failure and
31 skips in each Python job, with `6 not less than 0` in the bottom-up sync
test. The unauthenticated job-log request returned HTTP 403 (curl exit 22);
raw CI counts and stack traces were not newly retrieved.

**Root cause:** the test searched the first matching device/inode in all
directory syncs since upload creation. That is not the final sealing
boundary. Upload directories are synced and later removed before views are
created; their inode numbers may be reused. An earlier sync of the same
directory is also legitimate. The reported view-root position 0 is consistent
with reuse of the first upload-directory inode; CI inode reuse itself was
not independently observed. A deterministic local reproduction added a real
staging-root fsync before `_write_snapshot_tree`: the old assertion failed
with `3 not less than 2`, even though final bottom-up sealing was unchanged.
The unmodified standalone test passed locally.

Production `_seal_owned_directory` recursively seals/fsyncs children before
fsyncing their root. Both commit and view materialization call it before
no-replace publication, then fsync the publication parent before recording
metadata readiness. Those functions, `_fsync_directory`, native checks,
durability and execution gates are unchanged.

The test now captures only syncs from each sealing boundary up to publication,
asserts that every fixture child directory precedes its root, and requires a
parent sync after rename for both snapshot and source view. A positive
regression supplies an earlier staging-root sync. A negative regression
performs a real root-first fsync and suppresses the late root sync; it proves
the same assertion rejects this violation for both publication types.

Verification command notation for this addendum:

- `E` is `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost`.
- `P14` is `.venv/bin/python -B` (3.14.4).
- `P12` is `env PYENV_VERSION=3.12.11 python3.12 -B`.
- `P13` is `/tmp/synai-ci-db3a51b-313.gcLjVe/venv/bin/python -B` (3.13.5).
- `T` is the three separate unittest arguments
  `tests.test_web_distributed.DistributedFoundationTests.test_view_and_snapshot_directories_are_synced_bottom_up`,
  `tests.test_web_distributed.DistributedFoundationTests.test_publication_sync_order_ignores_earlier_root_sync`,
  `tests.test_web_distributed.DistributedFoundationTests.test_publication_sync_order_detects_parent_before_child`.
- `M` is `tests.test_web_distributed tests.test_web_foundation`.

| Command | Exit / run / fail / error / skip |
| --- | --- |
| `E P14 -m unittest -v` followed by the original failing selector only, before changes | 0 / 1 / 0 / 0 / 0 |
| `env -u TMPDIR PYTHONDONTWRITEBYTECODE=1 P14 -` with the old test and the real pre-sealing root-fsync injection described above | 1 / 1 / 1 / 0 / 0 |
| `E P14 -m unittest -v T` | 0 / 3 / 0 / 0 / 0 |
| `E P12 -m unittest -v T` | 0 / 3 / 0 / 0 / 0 |
| `E env PYENV_VERSION=3.13.5 python3.13 -B -m unittest -v T`, before dependency restoration | 1 / 3 / 0 / 3 / 0; missing `cryptography` |
| `E P13 -m unittest -v T`, after dependency restoration | 0 / 3 / 0 / 0 / 0 |
| `E P14 -m unittest M` | 0 / 102 / 0 / 0 / 0 |
| `E P12 -m unittest M` | 0 / 102 / 0 / 0 / 0 |
| `E P13 -m unittest M` | 0 / 102 / 0 / 0 / 0 |
| `E P14 -m unittest -v` followed by the original failing selector only, after changes | 0 / 1 / 0 / 0 / 0 |

Python 3.12/3.13 shims initially required their explicit `PYENV_VERSION`.
The existing 3.13 interpreter lacked declared dependencies. Only after that
import failure, a disposable venv was created using
`env PYENV_VERSION=3.13.5 python3.13 -m venv /tmp/synai-ci-db3a51b-313.gcLjVe/venv`
and populated with its `python -m pip install -e .` (exit 0). No host
installation, dependency-manifest edit or existing environment replacement.
The 3.14 and original 3.13 `pip check` commands passed; the latter did not
prove the missing project dependencies existed.

Full-suite command prefix `G` is
`env -u TMPDIR -u AGENT_CONTAINER_TESTS -u SYNAI_RUN_CONTAINER_TESTS -u SYNAI_TEST_CONTAINER_IMAGE -u SYNAI_RUN_OLLAMA_SMOKE PYTHONPATH=.:tests PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost`.
The commands were `G P14 /tmp/synai-ci-regression-discovery.py`,
`G P12 /tmp/synai-ci-regression-discovery.py` and
`G P13 /tmp/synai-ci-regression-discovery.py`, redirected respectively to
`/tmp/synai-ci-db3a51b-{314,312,313}.log`; the shell retained the Python exit
code after printing the final 18 lines.

The disposable runner discovers the **entire** standard suite, validates the
repository fixture root using production `Directory.revalidate()`, and
partitions by module using the same previously documented grouping. Core
must use default `/tmp`; Broker fixtures use the trusted repository root
because the sandbox's `/tmp` ancestry is untrusted to Broker. Each discovered
test runs once; no filter discards tests. The reproduction logic is:

```python
import os
import tempfile
import unittest
from pathlib import Path
from synai.broker.filesystem import Directory

def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test

def main():
    root = Path.cwd()
    authority = Directory(root)
    authority.revalidate()
    authority.close()
    cases = list(flatten(unittest.defaultTestLoader.discover("tests")))
    groups = {False: [], True: []}
    for test in cases:
        module = type(test).__module__.rsplit(".", 1)[-1]
        broker = (
            module.startswith("test_broker") and module != "test_broker_authority"
        ) or module == "test_quota_inspector_prototype"
        groups[broker].append(test)
    results = []
    for broker, tests in groups.items():
        if broker:
            os.environ["TMPDIR"] = str(root)
        else:
            os.environ.pop("TMPDIR", None)
        tempfile.tempdir = None
        results.append(unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(tests)))
    return 0 if all(result.wasSuccessful() for result in results) else 1

if __name__ == "__main__":
    raise SystemExit(main())
```

The executed runner additionally prints group sizes, exact skip reasons and
aggregate counts. Keeping the main guard allows process-spawn fixtures.
This grouping changes only test fixture roots, not production permission
checks or test coverage.

| Complete-discovery command | Exit / run / fail / error / skip |
| --- | --- |
| `G P14 /tmp/synai-ci-regression-discovery.py` | **0 / 918 / 0 / 0 / 4** |
| `G P12 /tmp/synai-ci-regression-discovery.py` | **1 / 918 / 3 / 0 / 4** |
| `G P13 /tmp/synai-ci-regression-discovery.py` | **1 / 918 / 3 / 0 / 4** |

All three Core/general groups ran 519 tests, with no failures/errors and four
opt-in skips. The Broker/fixture groups ran 399 tests: all passed on 3.14;
3.12 and 3.13 each failed the same three unchanged tests:

- `test_broker_registry_owner_vfs.PinnedVfsProcessTests.test_owner_registry_through_pinned_vfs_in_child_process`:
  the child cannot load the VFS and fails class setup (zero child tests).
- `test_broker_registry_owner_vfs.PinnedVfsFailClosedTests.test_unloadable_extension_with_matching_digest_poisons_the_process`:
  refusal occurs before the expected load attempt/process-poison latch.
- `test_broker_authority_lifetimes.AuthorityLatchTests.test_failure_during_successful_verification_cannot_repopulate_slots`:
  the two-second `entered.wait(2)` fixture assertion fails.

Both pyenv 3.12/3.13 builds have SQLite 3.46.1 but
`hasattr(sqlite3.Connection, "load_extension")` is **False**, explaining the
two VFS failures. No alternate `/usr/bin/python3.12` or
`/usr/bin/python3.13` exists. The remaining timing-sensitive fixture also
failed isolated runs; a diagnostic wrapper that only printed the unchanged
`verify_startup` result passed once, then ordinary reruns failed again.
This is not a green full-suite result or evidence that its failure is fixed.
No Broker source, test deadline, native gate, interpreter extension API or
test skip was changed to work around these limitations.

For the isolated Broker command table, `B12` is
`env TMPDIR=/home/luser/synai PYENV_VERSION=3.12.11 PYTHONDONTWRITEBYTECODE=1 python3.12 -B`;
`B13` is
`env TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 /tmp/synai-ci-db3a51b-313.gcLjVe/venv/bin/python -B`.
`A` is
`tests.test_broker_authority_lifetimes.AuthorityLatchTests.test_failure_during_successful_verification_cannot_repopulate_slots`.

| Command | Exit / run / fail / error / skip |
| --- | --- |
| `B12 -m unittest -v A` | 1 / 1 / 1 / 0 / 0 |
| `B13 -m unittest -v A` | 1 / 1 / 1 / 0 / 0 |
| `B12 -` loading `A`, with `verify_startup` wrapped only to print its original returned result | 0 / 1 / 0 / 0 / 0; printed `(False, ('filesystem_file_quota_mismatch',))` |
| `B12 -m unittest -v A`, ordinary rerun | 1 / 1 / 1 / 0 / 0 |
| `B13 -m unittest -v A`, ordinary rerun | 1 / 1 / 1 / 0 / 0 |

The four skips are disposable Agent container, Core container isolation,
configured service-image identity and live Ollama. No new skips were added.
The other 27 CI skips do not recur locally because existing native/Rust
fixture artifacts are available; this does not newly qualify their builds.
Expected injected-error logging, Starlette deprecations, asyncio slow-task
messages and the previously observed SQLite ResourceWarning remain.
Dependency consistency checks passed for all three validation environments.
`git diff --check` passed; production snapshot code and the entire CI workflow
are unchanged. Temporary validation environments/scripts/logs are removed
after their outcomes are recorded.

**CI regression resolved locally; remote validation still required.**
After operator authorization, `git push origin HEAD:main` publishes the local
repair commit and triggers the unchanged three-Python and native workflow.
No push was performed. Full 3.12/3.13 green local native integration still
needs extension-capable interpreters and resolution/qualification of the
unchanged two-second Broker fixture. These verification gaps do not justify
changing gates. Unjournaled snapshot-commit orphans, complete physical
view/staging accounting, hard index-worker bounds, fresh independent review
and actual host isolation/recovery/power-loss acceptance remain unchanged;
the historical A.5 and host sandbox remain **NO-GO**.

## Python 3.12-only policy migration — 2026-11-28

**Repository-level CI verification passed; separate host/runtime acceptance
remains blocked.**
This work started from clean `main` at
`ca3c2a1cb1ff57fdba1c453f1531a4084294c26c`. The user reported that GitHub
Actions run 46167679282 passed four jobs, including 918 Python 3.12 tests
with 31 skips; that historical report was not independently retrieved.

SynAI now declares `>=3.12,<3.13`, selects the 3.12 minor in
`.python-version` and Pipenv, and uses one Python test job. The native job
still includes the original Rust, VFS, fault-injection, protected-owner,
compiler-analysis, sanitizer and cross-language checks. The maintained Core
fixture and Playwright image use Python 3.12. The legacy sandbox image probe
still checks a minimum Python version inside user-provided task images; its
readiness and isolation checks were not changed.

### GitHub CI reconciliation — run 46171604995

The public GitHub Actions API reports that
[run 46171604995](https://github.com/bswiat1218/SynAI/actions/runs/46171604995)
completed **successfully** for the pushed commit
`ba02f679a83ca612b14620b28cc2397be817b04e` on `main`. Both jobs started
2026-11-28T17:39:02Z:

| Job | Conclusion | Verified steps |
| --- | --- | --- |
| [`tests` 141061044350](https://github.com/bswiat1218/SynAI/actions/runs/46171604995/job/141061044350) | Success, completed 17:41:04Z | CPython **3.12.16**, dependencies installed; full `unittest discover -s tests -v` ran **919 tests, 31 skipped**, in 109.466 s. |
| [`deterministic-native` 141061044108](https://github.com/bswiat1218/SynAI/actions/runs/46171604995/job/141061044108) | Success, completed 17:41:06Z | CPython **3.12.3**, SQLite **3.45.1**; all four Rust crates' debug/release tests, builds, formatting and clippy; VFS **20**, fault injection **8**, protected-owner **7+11**, cross-language **26**, GCC analyzer and ASan/UBSan **20+8**. Those Python native selections had no skips. |

Of the Python job's 31 skips, **25** required the Rust fixture harness,
**1** required the native integration executable, and **1** required the
VFS extension; all 27 were exercised by the successful cross-language and
protected-owner native steps. The other four were explicitly opt-in: three
container integration cases and the live Ollama smoke test. The historical
918-test/31-skip user report above refers to a different run.

Both public check-run annotations reported a non-failing Node.js 20 action
deprecation warning: GitHub forced the pinned actions to Node.js 24. No
Node.js tooling was changed as part of this migration.

Public run/job metadata was retrieved without credentials or repository
mutation:

```sh
curl -fsS -H 'Accept: application/vnd.github+json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' \
  https://api.github.com/repos/bswiat1218/SynAI/actions/runs/46171604995
curl -fsS -H 'Accept: application/vnd.github+json' \
  -H 'X-GitHub-Api-Version: 2022-11-28' \
  'https://api.github.com/repos/bswiat1218/SynAI/actions/runs/46171604995/jobs?per_page=10'
git ls-remote origin refs/heads/main
```

Unauthenticated requests to `/actions/jobs/141061044350/logs` and
`/actions/jobs/141061044108/logs` returned HTTP 403. Existing environment
authorization then retrieved both logs successfully; no credential is
recorded here. The downloaded job-log SHA-256 values were:

| Job | SHA-256 |
| --- | --- |
| `tests` | `a507ba99eb8b2d4591282f28f4746c6f429dc11404c46c79e7d427453fc5dd89` |
| `deterministic-native` | `37107cf5c8b06a8968db18691722b33bab25a9004008ac7f683c017d427587c7` |

GitHub CI establishes repository-level Python and deterministic-native
verification; it does not qualify the actual host, deployed identity,
container runtime, physical storage enforcement, protected registry owner,
recovery or power-loss behavior. The local sandbox results below are retained
as environment-specific evidence and do not require a local rerun to accept
this Python policy.

### Interpreter and dependencies

The existing `.venv` was not changed: its `pyvenv.cfg` names pyenv 3.12.11,
but its executable resolves to `/usr/bin/python3.14` and runs 3.14.4. The
installed pyenv 3.12.11 lacks SQLite extension-loading methods. A separate
Ubuntu CPython **3.12.3-1ubuntu0.17** runtime and virtual environment were
created at `.python-runtime-3.12-ubuntu` and `.venv-3.12-ubuntu`, respectively.
They use dynamically loaded `_sqlite3` and SQLite **3.46.1**.

For the commands below, `P=/home/luser/synai/.venv-3.12-ubuntu/bin/python`.
A wheel was installed from a clean source copy into that environment; from
`/tmp`, `$P -m pip check` returned `No broken requirements found`. Importing
all six declared runtime packages and the applicable `uvicorn[standard]`
modules succeeded from the installed wheel. Metadata boundary checks accepted
3.12.0 and 3.12.99 and rejected 3.11.99, 3.13.0 and 3.14.4; an actual
Python 3.14 pip installation also refused the package. A SQLite capability
probe verified extension loading, foreign keys, WAL, FULL synchronization,
checkpointing and DELETE journal mode.

An alternate standalone CPython 3.12.16 build had extension loading but
embedded SQLite 3.54.1. Nine of its 20 VFS tests failed because SQLite passed
`extend=2` to `xShmMap`, which this prototype rejects. That build also lacked
the dynamic `_sqlite3` module identity, memfd sealing constant and
`posix_spawn` session support needed by specific tests. These are separate
interpreter/engine limitations, not a reason to skip or weaken tests.

### Executed verification

| Command or check | Result |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 $P -B -m unittest -v tests.test_client_agent tests.test_web_distributed tests.test_repository_intelligence tests.test_context_engine tests.test_broker_authority tests.test_broker.SnapshotStagingTests.test_snapshot_content_digest_and_bounds_are_checked tests.test_web_container_isolation.CoreContainerProbeTests` | **146 passed**, no skips; includes snapshot, index, integration, Broker authorization and fixture-version regressions. |
| `SYNAI_REQUIRE_DIRFD_VFS=1 PYTHONDONTWRITEBYTECODE=1 $P -B -m unittest discover -s tests -v` from `/home/luser/synai/p.0H4dQ0`, default `/tmp` | **919 run, 36 failures, 261 errors, 4 skips**. The four opt-in skips were the Agent container, Core isolation container, service-image identity and live Ollama smoke tests. |
| CI's 26-test Python-to-Rust no-skip selection, default `/tmp` | **26 run, 20 failures**, no skips: fixture processes refused their writable/untrusted parent ancestor. |
| Rust `quota-inspector-native` debug tests | **54 passed, 4 failed**, no ignored tests; acquired-inventory fixtures require root-owned ancestors unavailable in this sandbox. Its later release/check stages were not established by that stopped run. |
| Rust `quota-inspector` debug and release tests | **21 passed each**; builds, formatting and clippy passed. The ABI crate's debug/release tests and checks passed; the protocol crate's tests, builds and checks passed. |
| `actionlint .github/workflows/ci.yml` (1.7.12), `git diff --check` | Passed. The actual CI interpreter preflight accepted 3.12.3/SQLite 3.46.1 and rejected Python 3.14 and optimized Python. |
| Extracted sanitizer runner controls | A passing real test was accepted; empty discovery, an insufficient count, eight skips and a missing required extension were rejected. |

All 261 full-discovery errors ended in
`BrokerError: Filesystem ancestor is untrusted`; the failures include the
same early authority refusal or Rust fixture startup refusal. The sandbox
exposes `/tmp` as UID/GID 65534, mode 1777, on tmpfs (magic `0x01021994`).
The VFS requires an ext-family filesystem, so executing the final sanitizer
CI block with source under `/tmp` also failed closed at VFS setup; it did
not pass or skip the required tests. The sandbox's current scratch policy
does not permit relocating scratch to the previously used checkout path.

Before that scratch restriction was supplied, `C_INCLUDE_PATH` was pointed
at separately extracted, signature- and SHA-256-verified Ubuntu development
headers. From an ext-family source copy, `make -C
/home/luser/synai/p.0H4dQ0/prototypes/sqlite-dirfd-vfs -B PYTHON=$P test`
passed **20 VFS and 8 fault tests**. An ASan/UBSan build of the same native
sources passed **20 and 8**, with no skips and `detect_leaks=0`; GCC
`-fanalyzer` passed all three C sources. Owner prerequisite and pinned-owner
tests passed **7 and 11** without skips. These executions predate the final
CI count/skip guard and do not by themselves establish that the revised
workflow passed; the later GitHub CI run above supplies that evidence.

An earlier focused run of 355 tests had one Broker watchdog call-count
timeout while Rust builds were competing for resources; the same test passed
alone afterward in the then-permitted trusted scratch environment. Another
initial full run on the unsuitable standalone build had 22 failures, 228
errors and 4 skips among 918 tests. These failures are retained as evidence,
not relabeled as passes.

A focused read-only security review found and prompted repairs for optimized
Python, missing fault extensions, fixture-version reporting and empty or
skipped sanitizer discovery. Its final pass reported no further actionable
finding, but independent model identity and an independent HEAD comparison
could not be verified. No container was executed, no host package installed,
and no Broker or sandbox readiness gate changed.

**Next offline milestone:** make Core snapshot storage crash-recoverable and
bounded. Journal ownership of snapshot-commit staging across publication and
crashes, retain or quarantine unknown objects, and account for bytes and
inodes in uploads, committed objects, staging, source views and retained
quarantined data. Add deterministic crash, concurrency and exhaustion cases;
physical enforcement still requires separately authorized host evidence.
Then provide a supervised index/context worker with hard resource and
cancellation bounds. Existing A.5 and host acceptance remain **NO-GO**.

## Crash-safe snapshot commits and storage accounting — 2026-11-28

Offline milestone started from `37cdcc1a53173a58d63a28751bf7eca356760b03`
(clean `main`). Authorized scope: repository code, tests, metadata migration,
offline verification, documentation and a local commit. No push, host or
privileged change, Broker activation, readiness change, index worker or
Phase 13F-B work.

### Implementation

- **Schema v10** (`synai/web/database.py`). Adds nullable, non-negative
  `charged_bytes`/`charged_inodes` to `snapshot_uploads`,
  `immutable_snapshots`, `snapshot_view_staging` and `snapshot_views`. Adds
  `snapshot_commit_journal`: snapshot/upload identity, phase
  `reserved|staging|sealed|published`, canonical manifest and digest,
  content bytes, charges, staging device/inode (NULL exactly in `reserved`)
  and `quarantined_at`. `snapshot_storage_entries.owner_type` now also
  accepts `commit`. The migration re-reads `user_version` under
  `BEGIN EXCLUSIVE`, so a concurrent upgrade is a no-op. Connections use
  `PRAGMA synchronous = FULL`. Legacy charges are backfilled from validated
  manifests on start; a row that cannot be derived keeps NULL and refuses
  admission.
- **Commit journal** (`SnapshotStore.commit`). The journal row, the
  admission check and the upload's `receiving → committing` transition are
  committed in one transaction *before* `mkdir`. The staging root identity
  and every created entry are then recorded in their own committed
  transaction after creation and before any data is written. Phases advance
  only after the matching file/directory fsync, bottom-up sealing and the
  no-replace rename plus parent fsync. The final transaction inserts the
  snapshot, re-attributes entries to `snapshot`, completes the upload and
  deletes the journal atomically. A journal is separate durable state, never
  rolled back with the operation it describes.
- **Uncertain commits.** After an exception the durable journal row decides:
  if it is gone (or unreadable) the outcome is treated as committed/unknown
  and everything is kept; otherwise only objects matching the in-process
  staging identity are removed, the journal is retired and the upload
  reopens. Cleanup failure quarantines the journal.
- **Recovery** (`_recover_commit_journals_locked`, run by `commit()` and
  `cleanup()`/`initialize()` under the lifecycle lock). Each row is validated
  (identifiers, phase, digest, canonical manifest, no conflicting snapshot),
  only phase-permitted locations are accepted, the root and the complete
  recorded tree must match, files may not exceed their manifest size and a
  full-length file must match its SHA-256. Removal is descriptor-relative.
  Expected entries created just before a crash and never recorded are removed
  only if still empty (`rmdir`, or a zero-length single-link regular file
  with unchanged identity) *and* they sit beneath a staging root whose
  durably recorded device/inode matches. The staging root itself is never
  removed on name and emptiness: a root created before its identity was
  recorded is quarantined and measured. Anything else, including filesystem
  errors, is quarantined: the journal remains, the upload stays `committing`,
  and recovery continues with other journals. Repeated recovery is
  idempotent.
- **Accounting** (`_storage_usage`, `_admit_storage`). Three dimensions:
  logical content (`max_storage_bytes`, `max_temporary_bytes`), reserved
  allocation (`max_storage_allocation_bytes`, default 4 GiB) and inodes
  (`max_storage_inodes`, default 262,144). A charge rounds each file and
  directory up to the filesystem allocation unit (≥4 KiB), adds 512 bytes per
  inode and the SQLite manifest copy. Active uploads, commit journals
  (including the duplicate staging copy), available snapshots (including
  retention-expired ones still referenced), source views and view staging use
  stored charges. Expired/quarantined objects, journal locations (summed),
  views of no-longer-live snapshots and unattributed names in the store root
  and its three subdirectories use max(stored, measured), measured with
  `lstat`/`scandir` only and a 65,536-entry budget. NULL/invalid counters,
  overflow beyond 2^62, measurement errors or exceeding the budget refuse
  admission. Every admission path (upload begin, commit, view
  materialization) holds the cross-process lifecycle `flock` and inserts its
  reservation in the same `BEGIN IMMEDIATE` transaction.

### Remaining uncertain states and limitations

- A crash between creating an upload directory in `begin()` and its metadata
  insert still leaves an unowned upload directory; it is retained, charged by
  measurement and blocks admission pending operator review.
- Unjournaled legacy commit orphans are retained and block admission.
- A crash between creating the commit staging root and recording its
  device/inode leaves only name and emptiness as evidence, which cannot
  distinguish it from an unrelated object; the journal is quarantined, the
  directory is kept and measured, the upload stays `committing`, and
  unrelated admission continues. Operator review is required.
- A non-empty unrecorded object, identity mismatch, unexpected entry or
  filesystem error quarantines the journal; operator review is required.
- Accounting is application-level admission, not a filesystem-enforced
  bound. SQLite database growth is approximated by per-inode metadata and the
  stored manifest. A hard physical guarantee requires a dedicated volume or
  quota on the authorized host. Offline tests do not prove power-loss safety
  or resistance to hostile same-UID filesystem/database mutation; Linux
  removes by name, so a same-UID process could race a rename between the
  identity check and `unlink`/`rmdir`.

### Executed verification (this run)

Interpreter `.venv-3.12-ubuntu/bin/python`: Python **3.12.3**, SQLite
**3.46.1**. `/tmp` in this command sandbox is `tmpfs`.

- `python -m unittest tests.test_web_snapshot_journal` — new module,
  **34 tests OK** (32 at first commit `90d6520`, plus two added by the
  revision below). Real `spawn` child-process termination (`os._exit`) at
  every commit boundary (journaled, staging created, unrecorded `objects`,
  staging recorded, unrecorded file, entry recorded, partial write, after
  file sync, sealed, before/after publication, before/after metadata commit)
  and during recovery (after an unlink, after removal before journal
  retirement); exception-injected failures and uncertain commits; foreign
  entry, symlink, substituted descendant, root inode change, modified
  content, forged journal identity and legacy orphan; recovery `EACCES`;
  exact allocation and inode boundaries, zero-byte files and the max-file
  boundary; commit duplicate reservation; view admission; retained expired
  snapshot/view measurement; summed journal locations; store-root extras;
  NULL/overflow counters and unbounded quarantine; final capacity contested
  by 6 threads and 4 processes; expiry blocked by an in-flight publication;
  v9→v10 backfill and concurrent-migration no-op.
- `python -m unittest tests.test_web_snapshot_journal tests.test_web_distributed`
  — **123 tests OK** after the revision (121 at `90d6520`; existing
  interrupted-commit test now asserts journal
  recovery; a legacy unjournaled variant asserts quarantine; downgrade tests
  drop v10 additions).
- `python -m unittest discover -s tests` — **946 tests: 36 failures,
  261 errors, 4 skips**. Every failure/error is in `test_broker*` (12
  modules) or `test_quota_inspector_prototype` (`filesystem_ownership_invalid`
  on `tmpfs`, Rust fixture readiness), the documented local sandbox
  limitation; none of these modules imports the changed code (the only Broker
  module that does, `test_broker_authority`, passed). Not retried.
- All 29 other test modules (`PYTHONPATH=tests python -m unittest
  tests.<module> ...`) — **554 tests OK, 4 skips**.
- No native code changed; native/VFS checks were not rerun. Repository-level
  Broker, Rust, VFS and sanitizer evidence for this commit must come from
  GitHub Actions after an authorized push.

### Review

A focused read-only review by the `SynAI Security Reviewer` subagent (same
model family; it could not execute tests or diff, so not independent
acceptance evidence) found no path by which invalid ownership evidence
deletes unrelated data. Findings and resolutions: F1 recovery `OSError`
aborted startup → quarantine and continue; F2 crash windows before an
identity record leaked quota permanently → remove still-empty expected
entries; F3 retained views not measured → measured; F4 journal locations
charged as max → summed; F5 store-root extras uncharged → charged; F6
concurrent v10 migration failed → version re-check under the exclusive lock;
F7 documentation wording → corrected. A re-review of the repairs found no
remaining concrete defect. F8 (pre-existing unused
`_remove_tree`, test-only callers) left unchanged as out of scope.

**Revision (critique of the first commit).** The F2 repair also removed an
unrecorded commit staging root when it was empty, owner-only and at the
expected name. That is pathname/emptiness evidence, not durable ownership,
and could delete an unrelated empty directory planted at that path. The
root-removal branch was deleted: such a root now quarantines its journal and
is kept and measured. Empty-entry cleanup remains only beneath a root whose
recorded identity matches. New tests
`test_unrecorded_empty_staging_is_quarantined_not_removed` (real child crash
at `staging_created`) and
`test_unrelated_empty_directory_at_staging_path_is_preserved` (crash at
`journaled`, then a planted empty `0700` directory) failed against the
previous code (2 failures) and pass after the fix; both assert the
directory is preserved with the same identity, the journal is quarantined,
the upload is refused, usage covers the charge and an unrelated upload still
commits. `staging_created` was removed from the auto-rollback boundary list.

Production sandbox, A.5 and host readiness remain **NO-GO**.

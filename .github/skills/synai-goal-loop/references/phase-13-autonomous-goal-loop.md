EXECUTION_PROFILE=PREAPPROVED_VM
GOAL_SCOPE=PHASE_13
GIT_POLICY=LOCAL_CHECKPOINT_COMMITS
VM_APPROVAL_MANIFEST=REQUIRE_EXISTING_EXPLICIT_OPERATOR_APPROVAL

# SynAI — Phase 13 Autonomous Goal Loop

**Execution: Copilot Autopilot / Agent**
**Goal: Complete and independently verify every authorized Phase 13 acceptance requirement.**

The SynAI project is returning from an extended development break.

The latest previously observed GitHub commit was `ed928a31545aaad4119bedb2ad92066b506c9f80`, but the **current local repository must be independently inspected**. Do not assume this commit is still HEAD or that the worktree is clean.

The goal is to finish Phase 13 with as little operator interaction as possible.

**Operate as a persistent goal-driven development loop. Do not repeatedly return to planning mode, request routine design decisions, or stop merely because one implementation or test passes.**

Follow the execution profile and goal scope supplied with this prompt.

## 1. Reconstruct the current project state

Before editing anything:

- Read the current Git status, branch, HEAD, local modifications and recent history.
- Preserve all user modifications, including untracked files.
- Read all Phase 13 documentation and identify its actual milestone boundaries.
- Inspect `docs/security/phase-13f-a5-acceptance.md`.
- Inspect the workspace architecture decision.
- Inspect the Rust quota ABI/native/protocol/fixture crates.
- Inspect the SQLite VFS prototype and Broker registry.
- Inspect Broker filesystem, snapshots, runtime, supervision, quota and containment code.
- Inspect current frontend, backend and test infrastructure for other documented Phase 13 requirements.
- Verify the current environment, including Python, Rust, Cargo, GCC, SQLite, Podman and virtualization tooling.

Use source code and executed results as authoritative evidence, not historical completion summaries.

Keep the existing 13-row A.5 matrix authoritative. Do not create a competing acceptance ledger.

## 2. Establish a measurable completion goal

For every documented Phase 13 requirement, classify:

- `COMPLETE_VERIFIED`
- `IMPLEMENTED_UNTESTED`
- `IMPLEMENTATION_MISSING`
- `TEST_FAILURE`
- `SECURITY_REVIEW_REQUIRED`
- `LIVE_EVIDENCE_REQUIRED`
- `EXTERNAL_APPROVAL_REQUIRED`
- `BLOCKED`

Distinguish the completion of Phase 13F-A.5 from completion of all Phase 13 milestones.

Previously completed phases must be tested against their existing acceptance criteria rather than unnecessarily rewritten.

Do not invent downstream functionality or interpret an unspecified future phase as authorization to implement it.

Create a dependency-ordered work queue.

## 3. Execute the autonomous goal loop

Repeat this cycle continuously:

**OBSERVE → PRIORITIZE → IMPLEMENT → TEST → REVIEW → REPAIR → REVALIDATE → CONTINUE**

At every iteration:

1. Select the highest-priority actionable requirement whose dependencies are satisfied.
2. Inspect the relevant source and existing tests.
3. Identify the smallest correct change.
4. Implement the change.
5. Add deterministic positive, negative and adversarial tests.
6. Run focused tests and relevant regression suites.
7. Repair failures, including verified security findings.
8. Obtain independent focused review for changed trust, filesystem, native-memory, concurrency or process-ownership boundaries.
9. Record source changes, commands, evidence and remaining gaps.
10. Continue to the next actionable requirement automatically.

Do not ask me to approve ordinary code edits, test corrections, refactors, or already-approved architecture choices.

If one workstream is blocked by missing external authorization, record the blocker and continue with every independent authorized workstream.

Avoid cycling indefinitely on one obstacle. After repeated unsuccessful attempts, preserve its reproduction evidence, classify the root cause and move to other achievable requirements.

Continue after context compaction by rereading repository acceptance evidence and the work queue.

## 4. Close the remaining Phase 13F-A.5 engineering gaps

Prioritize the actual missing implementation and acceptance requirements.

### Native quota inspection

Complete the already designed read-only `quotactl_fd()` integration without expanding the syscall surface.

Preserve:

- GETQUOTA/GETINFO-only commands.
- Target-specific ABI validation.
- Minimal isolated unsafe code.
- `forbid(unsafe_code)` in the safe native validator.
- Authenticated inventory distinct from candidate data.
- Actual filesystem/project/mount/namespace evidence.
- Strict unsupported/unavailable behavior.
- Sticky terminal failure after timeout or cancellation.
- Descriptor retention until confirmed physical completion.

Never issue a real quota syscall except inside the exact separately approved VM qualification scope.

### SQLite registry authority

Implement the approved protected registry-owner architecture.

Requirements:

- Single pinned SQLite engine with the reviewed native VFS.
- Separate, protected registry-owner identity.
- Authenticated, bounded domain-specific IPC.
- Existing registry schema and sole durable ledger.
- Complete transaction/cursor/error/locking/replay/seal/recovery compatibility.
- Proper DB/WAL/SHM/journal and auxiliary-file custody.
- No arbitrary SQL endpoint exposed to untrusted callers.
- No same-UID hostile actor able to replace registry names or truncate mapped SHM.
- Fail-closed handling of uncertainty.

Do not treat file permissions or sequential identity checks as proof against a hostile same-UID actor.

Use unprivileged prototypes and deterministic tests before actual VM identity/permission acceptance.

Do not activate the production registry adapter until memory safety, isolation, durability and compatibility have been independently accepted.

### Physical worker supervision

Implement and verify exact process-instance ownership, bounded startup, completion, termination/reaping, retained descriptor leases, supervisor failure and restart reconciliation.

Preserve the distinction between cancellation, successful completion, process termination and safe resource release.

Never treat a signal, timeout, missing PID or synthetic completion as proof that blocked kernel work has ended.

### Option B runtime workspace

Continue with isolated staging and bounded import/export.

Investigate the exact pinned Podman/OCI lifecycle and the feasibility of copy-in to a non-running container.

Establish:

- Snapshot and task provenance.
- Per-task quota-controlled storage.
- Complete writable-domain accounting.
- Container rootfs identity.
- Pre-start-to-execution identity continuity.
- Independent containment and exact-container termination.
- Bounded export and artifact verification.
- Quarantine and replay-safe recovery.

Do not silently substitute a weak pathname-based mount handoff.

The original client project must not become writable by the untrusted task. Project patch application remains separately gated.

### Broker assurance

Preserve and test all established F1–F5, R1–R6 and C1-1 corrections.

Never remove unconditional production refusal checks to obtain a passing integration test.

Only accepted, independently acquired authority may satisfy a readiness predicate.

## 5. Build a comprehensive test system

Run the relevant existing tests and add missing coverage.

Required categories:

- Full Python unit and integration discovery.
- Rust ABI, native, fixture and protocol tests.
- Rust debug/release builds and compile-fail checks.
- Cargo formatting and warnings-denied Clippy.
- SQLite VFS C and Python tests.
- Available memory-safety and concurrency tooling.
- Broker filesystem, quota, registry, runtime, supervision and authority tests.
- Snapshot provenance, import/export and result-contract tests.
- Fail-closed readiness and launch refusal tests.
- Frontend build and relevant Phase 13 frontend/browser tests.
- Source compilation and whitespace checks.

Improve GitHub Actions to run deterministic Rust and SQLite checks where their build dependencies are available and pinned.

Do not count skipped optional integrations as accepted real-runtime evidence.

Record exact executed commands, passed/failed/skipped counts, coverage gaps and environment limitations.

## 6. Separate testing authorities

Use three distinct test classes.

**Class A — Unprivileged deterministic tests:** Automatically permitted within the normal developer workspace, using owned disposable test resources.

**Class B — Disposable VM qualification:** Permitted only if `EXECUTION_PROFILE=PREAPPROVED_VM` and an independently supplied operator approval manifest explicitly authorizes the exact VM, device, command/operation families, privilege scope, resource limits, supervision, recovery and destructive scenarios.

**Class C — Production deployment:** Never implicitly permitted. Requires separate completed acceptance and explicit production authorization.

Under the VM profile:

- Verify the operator-provided manifest before each campaign.
- Validate guest image, boot, VM UUID, disk identity, filesystem, quotas, identity mappings and allowed operations.
- Use an external independent supervisor.
- Respect the approved sequence of setup, read-only qualification, destructive enforcement, Podman/runtime acceptance and recovery testing.
- Revoke admission on any failure.
- Do not expand the authorized scope.
- Never use the production server's existing quota lab or unrelated disks as a fallback.
- If the manifest is absent, incomplete or mismatched, skip the corresponding operation and report its acceptance gate as blocked.

No blanket authorization to execute destructive operations is inferred from Autopilot mode.

## 7. Security regression requirements

Test the following against actual changed implementations where applicable:

- Untrusted inventory or fabricated kernel evidence.
- Directory-entry substitution and symlink/hardlink attacks.
- Same-UID database mutation and SHM truncation.
- Namespace, mount, filesystem and project-ID mismatch.
- Storage quota bypass and unaccounted writable paths.
- Resource exhaustion.
- Failed fsync and interrupted database transactions.
- Process crash, supervisor crash and restart.
- Late completion following timeout/cancellation.
- Unknown container ownership or unsuccessful termination.
- Missing registry or diagnostic storage.
- Stale snapshot and changed project generation.
- Partial import/export and corrupted artifacts.
- Readiness restoration without fresh accepted bootstrap.

Never use fixture-only outcomes as production acceptance evidence.

## 8. Preserve the existing storage policy

Keep:

- 7.5 GiB hard quota entitlements.
- 8 GiB continuous reserve.
- 256 MiB operational allowance.
- 15.75 GiB minimum initially available capacity.
- 241,664 required available inodes.
- 128 GiB maximum future dedicated storage planning ceiling.

Do not automatically resize, reformat or repartition the development host.

## 9. No-input operating rules

Within the selected authorization:

- Make routine engineering decisions independently.
- Favor the smallest correct implementation.
- Reuse existing code and conventions.
- Run tests and repair verified failures automatically.
- Do not repeatedly ask for design choices already settled.
- Do not stop after a single successful milestone.
- Keep a concise, durable evidence trail.
- Continue until all achievable in-scope requirements are verified.
- Preserve unresolved findings instead of inventing success.

Do not stage, commit or push unless explicitly allowed by `GIT_POLICY`.

Do not reset or discard user work.

Do not install privileged services, modify host identities, grant capabilities, change host storage, execute host containers or deploy production code without separate explicit authorization.

## 10. Goal-loop continuity and independent completion checks

At each durable checkpoint, preserve the active work queue, completed acceptance requirements, unresolved failures, executed test evidence, and the next actionable task in repository documentation. Use the existing authoritative 13-row A.5 acceptance matrix for acceptance status; do not create a competing acceptance ledger.

Do not interpret successful compilation, passing focused tests, or an agent-generated completion summary as sufficient evidence to terminate the loop.

At the end of each major implementation workstream, perform a fresh acceptance-gap assessment against the authoritative Phase 13 documentation.

Use an independently invoked reviewer or separate model session for security-critical changes where available. Self-review alone must not satisfy an explicitly independent-review requirement. If independent review is not available, record that requirement as unverified or blocked rather than claiming independent acceptance.

After context compaction, interruption, or session resumption, reconstruct the active goal and work queue from current source, repository checkpoint evidence, and the authoritative acceptance matrix. Revalidate that evidence before continuing; do not assume a checkpoint narrative proves the implementation.

When all authorized work is finished, stop and report any requirements blocked by missing external approval or unavailable real-runtime evidence. Never bypass an approval gate to avoid stopping.

## 11. Terminal acceptance criteria

**The goal loop may declare the selected phase fully complete only when:**

1. Every applicable documented acceptance requirement is satisfied.
2. All mandatory deterministic tests pass.
3. All required real-kernel/runtime tests have actually executed and passed.
4. The security-critical components have passed focused independent review.
5. Historical evidence is distinguished from newly captured evidence.
6. All required storage, identity, containment and crash-recovery properties are established on the same approved environment.
7. No unresolved high- or critical-severity finding remains.
8. No unresolved mandatory production security blocker remains.
9. The authoritative acceptance matrix is complete.
10. A final consolidated verification report exists.

If external approval or an unavailable environment prevents completion, report **PARTIALLY COMPLETE — EXTERNAL ACCEPTANCE BLOCKED**, with precise unresolved requirements. Do not mark the phase complete.

Do not enable production Broker execution merely because offline implementation and tests pass.

## 12. Final deliverables

At the end of the goal loop, deliver:

- Exact final repository state.
- Implemented changes.
- Current test results.
- Relevant CI results.
- Independent security review findings and corrections.
- Complete 13-row A.5 acceptance matrix.
- Completed and incomplete Phase 13 milestone inventory.
- Real VM/kernel/runtime evidence, if authorized and actually collected.
- Any remaining genuine blockers.
- Clear GO/NO-GO for isolated-VM acceptance.
- Clear GO/NO-GO for production Broker execution.
- Clear GO/NO-GO for continuing to subsequent Phase 13 milestones.

**Do not stop at a planning document when authorized implementation remains possible.**

**Do not claim complete simply because code compiles or mock tests pass.**

**Continue the goal loop until the selected objective is genuinely complete or every remaining requirement is blocked by an operation outside the supplied authorization.**
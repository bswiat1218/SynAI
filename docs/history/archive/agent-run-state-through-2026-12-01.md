# Phase 13 autonomous engineering checkpoint

> **Archived checkpoint.** This is the accumulated goal-loop working state from 2026-11-27 to 2026-12-01, moved here unchanged apart from link targets. It is not project status and not an acceptance record. Path mentions in plain text use the locations of the time; see the [relocation table](../README.md#relocated-documents). The live checkpoint is [`docs/development/agent-run-state.md`](../../development/agent-run-state.md); current state is in [project status](../../overview/project-status.md).

## Current-HEAD CI remediation — 2026-12-01T07:59Z

- **Starting state:** clean `main` at `59f0c47dc31c4d120bff320d8d973e0d2b587405`.
  The authenticated failure logs for runs `46600344748` and `46314002396`
  show the same three Python and four native owner fixture failures. Both
  frontend and diagnostic jobs passed. See the [CI verification entry](../verification/phase-13-verification.md#phase-13f-e-ci-fixture-remediation--2026-12-01).
- **Changes:** aligned four test files with claim-time, atomic slot release,
  cancellation-aware finalization, inspection custody and restart quarantine.
  No production or workflow changes; no previous commit rewritten.
- **Evidence:** Python 3.12.3: four native owner failures reproduced before
  edits; owner discovery 8/8 and related custody/task suites 267/267 after.
  The four filesystem-backed cases still require trusted CI: local `/tmp`
  fails ancestry validation before the assertions. Native header and inventory
  prerequisites also differ here; exact local results are in the report.
- **Next action:** operator pushes the local fixture-remediation commit and
  checks all four jobs on that exact SHA. No automatic push or host action.
  Offline acceptance not established; production execution remains NO-GO.

## Fresh bounded review — 2026-12-01

- **Scope/state.** `main` at `026fe117ec3a3fd4233fc52436816e0a1ee863bf`,
  one local commit ahead of `origin/main`; the worktree was clean before this
  documentation update. No push, host change, Podman or production dispatch.
- **Review.** A fresh static SynAI Security Reviewer pass found no
  high-confidence findings in the latest custody repairs. It ran no tests and
  reported Claude/Anthropic without exact version or independence. Recorded
  fail-closed gaps and missing negative tests are in
  [verification](../verification/phase-13-verification.md).
- **Status.** Offline NOT ACCEPTED; production NO-GO. Trusted full/native CI,
  a verifiably independent review, protected history anchoring and
  independent physical supervision remain open.
- **Next action.** Run trusted CI for the committed diff, or approve a
  private scratch directory outside the checkout with verified ancestry.

## Final custody regression — 2026-12-01T06:23Z

- **Scope/state.** Phase 13F-E offline remediation on `main`; checkpoint
  commit `1fd830fde26aba8f6086df55e4d89124db36f903` contains the preceding
  implementation. It appeared during recovery and is preserved without
  amendment. Final registry-backed tests and documentation are being committed
  separately. No push, host mutation, Podman, production dispatch, client patch
  or readiness bypass is authorized. Authoritative scope:
  [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md),
  [13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md) and
  [verification](../verification/phase-13-verification.md).
- **Repairs.** Refuse free-slot release without exact ownership, retain
  inconclusive inspection custody, verify full removed-container identity and
  runtime trust, and recheck registry custody before further runtime/file
  cleanup. Completion's authority helper is defined before use and custody is
  rechecked after termination. Registry-backed tests cover completion and
  per-file cleanup revocation.
- **Executed evidence.** Python 3.12.3/SQLite 3.46.1: 343 combined tests before
  the last two test-only additions; 110 affected Broker/owner/transport tests
  afterward; 20 explicit worker/child lifetime tests; 252 web/Chat/OpenAPI tests
  on rerun. Current Python-generated OpenAPI matched the checked-in JSON
  byte-for-byte. The unchanged snapshot publication-ordering test failed in the
  first web batch, passed alone, then the batch passed. A nonexistent child
  module selector was corrected to the existing lifetime selectors. Node
  22.22.1: typecheck, 68 frontend tests, build and generated-schema check passed.
  Exact commands and limitations are in [verification](../verification/phase-13-verification.md).
- **Open gates.** Offline NOT ACCEPTED; production NO-GO. Trusted full
  discovery/native CI, protected history-deletion anchoring, physical custody
  across restart, exclusive supervision and stream-bound mTLS pinning remain
  unverified. Default `/tmp` is `nobody:nogroup` mode 1777; no approved trusted
  external scratch exists. Cleanup callbacks cannot recall in-flight syscalls.
  Legitimately reused slots can be quarantined on restart; resolving that
  requires reviewed allocation provenance/exclusive custody. Legacy or lost
  release responses may strand tasks. Reviewer model/independence is unknown.
  The retained reviewer ID returned `No agent found`; the requested follow-up
  is unavailable, not passed.
- **Handoff.** Final tests/evidence are ready for a separate local commit with
  the required trailer; tracked frontend test caches were restored without
  altering source. Preserve the checkpoint commit, do not amend or push.
- **Next action.** Obtain trusted current-commit full/native CI or explicit
  private-scratch authorization and a fresh bounded review. Do not infer host
  qualification or offline acceptance from the focused fixture results.

## Slot-domain custody follow-up — 2026-11-29T21:12Z

- **Scope/state.** Phase 13F-E remediation on `main`, HEAD `f3e6bb8`; this
  session's changes are staged and unstaged. Authority remains limited to
  offline implementation and deterministic testing. See
  [verification](../verification/phase-13-verification.md) and
  [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md).
- **Changes/evidence.** Pending inspection cannot be superseded; legacy
  pending releases acquire uncertain custody atomically before quarantine;
  and admission/reconciliation fence historical slot custody and reassigned
  slots. Python 3.12: 334 combined tests before the final slot guard, then
  100 affected Broker/owner/transport, 20 worker/child and 252 web/Chat tests
  passed. Frontend typecheck, 68 tests, build and schema check passed. The
  final scoped review is pending; independent-model status is unverified.
- **Gates.** Offline and production NO-GO: trusted full current-diff
  discovery/native CI, protected history anchoring, independent restart
  custody and stream-bound mTLS pinning are unproven. Default `/tmp` fails the
  unchanged ancestry predicate. No host changes, Podman or dispatch occurred.
- **Next action.** Incorporate the review, repair demonstrated findings and
  revalidate; update the report and commit the authorized changes locally
  without pushing.

## Custody serialization and deadline guards — 2026-11-29T20:53Z

- **Scope/state.** Phase 13F-E offline remediation on `main`, HEAD
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`; index and worktree contain this
  session's changes. Authority is limited to repository implementation and
  deterministic tests; no push, host changes, Podman, production dispatch,
  client patch or readiness bypass. See [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md),
  [13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md) and
  [verification](../verification/phase-13-verification.md).
- **Changes.** The owner proxy refuses unsupported terminal custody claims
  and uses its own clock. Broker claims and reconciliation recheck deadlines
  at lock, commit and dispatch boundaries; cleanup and staging check before further
  mutations. Shared-registry admission/dispatch now fences overlapping ordinary
  operations, the local task lock spans durable result publication, and pending
  or inconclusive removal prevents later inspection and cleanup across instances.
  Active workers block both containment and cleanup; monitor containment is
  recorded as an effect. Normal cleanup completes its operation atomically with
  slot release and publishes its Core result afterward. Restart quarantines
  pending releases, and watchdog/recovery actions reserve durable Broker
  custody before runtime work. Without quarantine/custody authority, emergency
  containment is refused. These are fail-closed guards, not kernel-enforced
  termination.
- **Evidence.** The combined task/API/worker/reconciliation/transport/owner
  batch passed 323 Python tests before the last release/deadline guards;
  91 affected Broker/owner/transport tests and 20 selected worker/child
  lifetime tests then passed. The web/Chat/OpenAPI batch passed 252 tests
  before these guards. Frontend typecheck, 68 tests, build and schema check
  passed again. Exact commands and scope are in
  [verification](../verification/phase-13-verification.md). A narrow review identified six
  findings, followed by two further cross-instance races; all were reproduced
  and repaired in fixtures. Additional premature-publication and recovery
  inspection gaps were also reproduced and repaired. Reviewer model identity
  and independent-model status were unavailable. A final bounded follow-up
  and the latest affected batch are in progress.
  The modified native owner/VFS fixture has not been rerun on this diff.
- **Outstanding.** Trusted full current-diff discovery and native CI require
  an approved trusted environment; default `/tmp` is rejected by unchanged
  ancestry checks. Independent-model review, physical worker supervision
  across restart, protected history anchoring and stream-bound mTLS pinning
  remain unverified. Offline and production acceptance remain NO-GO.
- **Next action.** Incorporate the narrow security review, repair any
  demonstrated issues, revalidate, then record and commit the authorized
  changes locally without pushing.

## Custody and admission follow-up — 2026-11-29T19:53Z

- **Scope/state.** Uncommitted Phase 13F-E remediation on `main`, HEAD
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`. The index and worktree contain
  this session's changes. Authority is offline implementation and tests;
  no push, host changes, Podman, production dispatch, patch application or
  readiness bypass. See [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md) and
  [verification](../verification/phase-13-verification.md).
- **Repairs.** The non-activated owner proxy refuses release without
  independently protected custody evidence. A second Broker instance cannot
  inspect, clean or release an uncertain operation; the registry also
  rejects its release. A rejected `prepare` retains Core's slot because
  allocation may already have occurred. Broker claims are checked for expiry
  after the write lock and before commit. The fake Broker follows the same
  uncertain-custody refusal. Reservation ordering, task/version binding and
  reapproval fences remain enforced.
- **Evidence.** A deterministic two-instance asyncio/SQLite test reproduced
  unsafe slot release with a live simulated worker; no live kernel-custody
  claim follows. An expiry-at-lock test first admitted an expired signed
  claim and now rejects it; expiry before commit rolls back and an unexpired
  claim still succeeds. The first 279-test affected batch found two stale
  transport expectations for rejected prepare; five focused transport and
  allocation cases then passed. The full affected batch is rerunning.
- **Outstanding.** The original static review did not establish model
  independence, and its follow-up failed without a result. A new review is
  narrowly scoped to the subsequent Broker fences. Exclusive crash-safe
  Broker-instance ownership, independently retained child custody,
  stream-bound mTLS pinning, a protected history-deletion anchor, trusted
  full current-diff discovery and current-diff native CI remain unproven.
  Offline and production acceptance remain NO-GO.
- **Next action.** Complete the affected tests and narrow review, record
  exact results, update the verification report and commit the authorized
  work locally without pushing.

## Security-review repairs — 2026-11-29T19:39Z

- On uncommitted `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`, reproduced
  reversed execution/reservation ordering, queued recovery against a replaced
  approval, cross-task/future-version command records, reservation-only
  admission, and incompatible owner-proxy methods. Recovery and admission now
  fence these cases without revoking a replacement approval; the workbench
  explicitly shows an invalid reservation.
- An authenticated owner-IPC peer could fabricate physical cleanup and free
  a slot, reproduced using the actual proxy and an in-memory registry. The
  non-activated proxy now refuses both normal release and reconciliation
  finish pending independent physical-custody evidence. The late quarantined
  container identity uses the corrected proxy method. No runtime was invoked.
- Focused owner/custody/reconciliation tests passed 17 cases. Frontend
  typecheck, 68 tests, build and generated-schema check passed. The first
  270-test Python batch found one changed direct-runner error code; its
  regression was fixed and the focused cases passed. The full affected batch
  is rerunning. The reviewer is still clarifying the two cross-ledger/custody
  claims. Reviewer model independence, trusted full discovery, current-diff
  native CI and live-host proof remain outstanding.
- **Next action:** incorporate the reviewer follow-up, complete Python
  regression and document exact evidence; keep offline and production NO-GO
  unless every required acceptance gate is met.

## Final security review — 2026-11-29T19:25Z

- A fresh static SynAI Security Reviewer reported six concerns: concurrent
  Broker instances and worker custody, owner-IPC cleanup proof, reversed
  execution/reservation events, reapproval before queued recovery, prepare
  failure across the Core/Broker ledgers, and owner-proxy API incompatibility.
  The reviewer did not inspect the combined diff or execute tests; its model
  and independent-model status are unknown. These are review claims until
  reproduced. The reviewer is clarifying the first and fifth findings.
- All prior 264-task, 252-web, 130-authority/API, final 44-API and 67-frontend
  test results remain fixture evidence, not live-host acceptance. The API and
  frontend contracts include exact-version execution reservation. Worktree
  and index remain uncommitted on `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`.
- **Next action.** Reproduce the event ordering, stale recovery and owner-proxy
  findings, repair verified regressions, assess the remaining custody claims,
  rerun affected tests, update verification and commit without pushing.

## Execution reservation and final regression — 2026-11-29T19:06Z

- **Scope/state.** Phase 13F-E offline remediation remains uncommitted on
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`; the index and worktree both
  contain this session's changes. No host configuration, Podman, production
  dispatch, client patch application or readiness bypass is authorized.
  Authority: [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md) and
  [verification](../verification/phase-13-verification.md).
- **Latest repairs.** Reconciliation now rechecks evidence deadlines after
  lock waits and at receipt; physical worker/staging admission rechecks
  cancellation, custody and lease authority. Retain and inspection paths
  bound SQLite materialization. A delayed execution HTTP request could
  previously be absent from the durable log when a reloaded tab re-enabled
  Execute. A session/project-bound, idempotent reservation now precedes
  dispatch, and a reservation alone is not recovered as execution. The UI
  requires its new reservation response and refuses to dispatch after unmount;
  reload shows the reservation as uncertain and disables retry. A focused
  reproduction showed mutations ignored a supplied stale session binding;
  all task mutations now require and check it. Additional reproductions
  showed that a reservation could survive a changed/reapproved plan and that
  a legacy queued execute could be reactivated by a later reservation.
  Reservations now bind the exact approval/plan/authority and are rechecked
  at dispatch and admission; unreserved legacy commands cannot be recovered,
  admitted or retroactively reserved. A reservation must also match the exact
  task state version displayed before the request, preventing a stale page
  from implicitly selecting a replacement approval. Command event reads are
  limited to 4 KiB in SQLite and reject malformed or duplicate-key JSON.
- **Evidence.** Python 3.12.3: seven focused API/authority tests passed,
  including NO-GO, same-key concurrency, cancellation and recovery.
  Frontend typecheck and six focused UI tests passed, including delayed
  reservation and execution responses across unmount/reload. An initial
  frontend invocation failed because it ran at the repository root; the
  corrected `npm --prefix web` commands passed. OpenAPI and TypeScript
  contracts were regenerated with Python 3.12. The worker/API batch passed
  264 tests before the final displayed-version binding and bounded command
  reads; the affected authority/API suites then passed 130 tests. A related
  252-test batch had one unchanged snapshot-publication ordering failure;
  that case passed in isolation and the full batch passed without competing
  suites. Frontend typecheck, 67 tests, build and generated-schema check passed.
  The full API suite passed 44 tests after hardening legacy replay.
- **Outstanding.** A fresh focused SynAI Security Reviewer review is running;
  model identity and independent-model evidence must not be assumed. Full
  current-diff trusted discovery/native CI, independent worker supervision,
  protected history anchoring and stream-bound mTLS pinning are not proven.
  Default `/tmp` remains rejected by unchanged Broker ancestry checks.
  Runtime/production and offline acceptance remain NO-GO pending evidence.
- **Next action.** Investigate the focused review, update verification, then
  commit locally without pushing.

## Focused re-review findings — 2026-11-29T18:53Z

- The static SynAI Security Reviewer re-reviewed current source and reported
  nine additional concerns: start-gate revocation, approval expiry after
  sampling, lost late container identity, full checkpoints blocking cleanup,
  reconciliation deadlines, physical-work admission races, indefinite joins,
  corrupt-history memory bounds and delayed command arrival across reload.
  These are reviewer arguments, not yet reproduced findings. The reviewer
  could not inspect the actual diff or run tests, and model identity and
  independent-model evidence were unavailable.
- Focused failing-then-passing tests reproduced approval, owner and snapshot
  expiry during admission; full checkpoints blocking cleanup; legacy
  multibyte detail refusal; a late container ID lost after quarantine; and
  revocation before and after the locked start. Admission rechecks live
  authority at grant. Cleanup preserves the checkpoint and validates the
  existing cleanup event; legacy reads remain character-bounded. Late IDs
  stay quarantined; start rechecks under its gate and attempts exact
  containment after an ambiguous start. Only controlled doubles and an
  in-memory real registry were used; no runtime was invoked.
- **Next action:** investigate reconciliation deadlines and physical-work
  admission barriers, then the remaining memory and browser-reload concerns.
  Keep custody and slots fail-closed; do not infer acceptance from fixtures.

## Security-review follow-up — 2026-11-29T18:30Z

- **Scope/state.** Uncommitted Phase 13F-E offline remediation on
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`; no push, host mutation,
  Podman, production dispatch, patch application or readiness bypass.
  Authoritative requirements remain [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md)
  and [verification](../verification/phase-13-verification.md).
- **Reproduced and repaired.** Real SQLite lock contention admitted expired
  approval/owner and Broker claim authority; clocks now sample after writer
  lock acquisition. Failed/refused operations with a non-existent bound
  claim now refuse release. Canonical and bounded pending-request/audit reads
  and indexed schema-v18 lookup prevent duplicate-key dispatch and unbounded
  inspection. The SQLite bound is 16 MiB, accommodating measured legacy
  multibyte task rows over 11 MiB; new task JSON uses UTF-8 byte bounds.
  Queued cancellation settles only when owner-generation evidence proves no
  acquisition; ambiguous custody remains blocked. An isolated Broker test
  reproduced staging after cancellation-resistant snapshot retrieval; the
  monitor fence and a fresh pre-staging lease check now refuse it. Mocked
  container creation also reproduced a start after containment, and a
  separate test reproduced revocation before the monitor tick; start now
  rechecks the lease and cancellation fence and remains quarantined on an
  ambiguous outcome. These tests do not invoke a runtime. Durable
  prepare/execute request flags disable replay after UI refresh.
- **Evidence.** Python 3.12.3: the five-module task/API/reconciliation/
  transport/worker batch plus isolated Broker fence tests passed 243 tests;
  seven focused tests passed after the final wall-clock start check. An
  earlier 235-test batch had three stale threshold/version expectations
  corrected before the rerun.
  The related web/Chat/planner/snapshot/Broker-authority batch passed
  252 tests. Six isolated Broker race/Core authority/OpenAPI tests passed;
  queued-cancellation, expired-lease, pending/audit, UTF-8 and migration
  cases also passed focused reruns. Frontend typecheck, 61 Vitest tests,
  production build, TypeScript schema check and `git diff --check` passed.
  Default `/tmp` remains rejected by unchanged Broker ancestry checks.
  No current-diff trusted full discovery or native CI has run.
- **Outstanding.** The fresh focused security review is in progress; record
  reviewer identity only if actually supplied. Pending/acknowledged task changes at
  maximum generation may need a cross-tab reload, session replacement may
  strand a slot, and missing independently retained worker custody, protected
  history anchor and pre-dispatch stream-bound TLS pinning remain fail-closed.
  Offline acceptance and production remain NO-GO pending required evidence.
- **Next action.** Investigate the focused re-review, update verification and
  attempt the authorized local commit.

## Security-review remediation — 2026-11-29T18:10Z (historical)

- **Baseline/scope.** HEAD remains
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`; the offline remediation is
  uncommitted. No host configuration, Podman, production dispatch, patch
  application or readiness bypass is authorized.
- **Review and repairs.** A fresh SynAI Security Reviewer performed a static
  review; its model identity and independent-model status are unavailable.
  Focused failing-then-passing tests cover failed worker-custody persistence,
  expired-owner fencing, consumed descriptor reuse, stale pending evidence,
  duplicate/mismatched claims, claimless effectful operations and a legal
  nonpositive SQLite evidence rowid. Schema v17 migrates earlier v16
  databases while preserving pending tasks and legacy backlog; generation is
  mandatory for every task admission and exhausted generations refuse new
  tasks. A migrated pending task and legacy backlog can still be acknowledged
  at the maximum generation without a replay clearing a later task. Frontend
  recovery accepts server-valid Unicode, verifies the current
  pending identity after create responses, and bounds mutations while retaining
  explicit retry identity and allowing cancellation after unknown execution.
- **Additional adversarial repairs.** Tests reproduced acceptance of stale
  worker-custody evidence from a newer expired owner or a generation advanced
  twice; settlement now requires the matching owner generation or its
  immediately fenced successor. A real retained-child test covers that
  successor path. A separate SQLite probe showed `substr` can materialize a
  value up to the default 1,000,000,000-byte engine limit. The dedicated
  release-validation connection now limits strings/rows to 4 MiB; oversized
  current or historical evidence refuses and retains the slot.
- **Follow-up review.** The SynAI Security Reviewer reported: (1) time sampled
  before a SQLite writer lock can outlive an owner/approval lease; (2) failed
  operations need reverse claim-binding checks; (3) the new 4-MiB engine
  limit rejects previously accepted multibyte task rows; (4) inspection and
  pending-request reads also need bounded validation; (5) queued cancellation
  can remain nonterminal after restart; (6) a snapshot may stage after a
  delayed fetch despite cancellation; (7) an ambiguous queued execute can
  re-enable on reload. Model identity and independent-model status were not
  available. Investigate with reproductions and repair before another review.
  Findings (3) and (7) have already been reproduced; in-progress task-detail
  flags fix (7), while (3) still fails until the length policy is corrected.
- **Demonstrated transport regression.** A loopback mTLS test showed a
  CA/hostname-valid but differently pinned peer received a signed removal
  before the leaf mismatch was checked. Real mTLS reconciliation now refuses
  before dispatch with `broker_peer_pinning_unavailable`; inspection reports
  evidence/removal unavailable. Test-double reconciliation remains controlled.
  A subsequent focused mTLS test passed with no request sent and the slot held.
- **Current validation.** Focused regression tests for the fixes above passed.
  The five-module custody/API/reconciliation/transport/worker batch passed
  223 tests after the stale-owner and initial SQLite-bound repairs but before
  the new task-detail flags and follow-up review changes. The
  related web, OpenAPI, Chat, planning and snapshot batch passed 249 tests.
  Full frontend typecheck, 60 tests and build passed before the latest
  stale-response message edit. Focused new custody and history tests passed;
  final affected reruns and review remain necessary. An initial five-module Python run had five expected
  regression failures after owner-fencing and first-pass cursor changes; its
  affected tests were updated to assert the new fail-closed behavior and five
  focused reruns passed. The frontend typecheck passed after fixing narrowing
  errors. A same-session cross-tab CSRF rotation test passed: a stale token
  refuses without a mutation, and explicit refresh permits exact replay.
  Two Python cases and one UI case for maximum-generation recovery passed
  after first reproducing the deadlock. The TypeScript OpenAPI generator's
  `--check` passed. Local SQLite is 3.46.1, not the native CI job's pinned
  3.45.1, and its pinned Rust toolchain is unavailable.
- **Outstanding.** Full local discovery needs separately approved trusted
  scratch outside the checkout or a trusted CI run. Session loss can strand
  an uncertain slot; history scans can starve under unrelated writes or expire
  before full validation; no protected deletion anchor or independent
  supervisor proof is established. A synchronous worker can hang outside a
  bounded kernel-custody path. Stream-bound pre-dispatch TLS pinning requires
  a separately reviewed implementation. Production and offline acceptance
  remain NO-GO pending these gates and review evidence.
- **Next action.** Reproduce and address the high-priority timing, multibyte,
  claim, history and cancellation findings; assess the Broker staging race
  with a deterministic test. Finish task-detail flags, rerun affected tests
  and obtain a focused re-review before committing without pushing.

## Phase 13F-E offline acceptance remediation — 2026-11-29T17:27Z

- **Scope/baseline.** Clean `main` at
  `f3e6bb8baef0487a2840352cf7b5444a15e21dbf`. The user reports Actions
  run 46285167290 passed 1,184 Python tests (31 skips), deterministic-native
  and toolcache diagnostics. This is prior CI evidence, not a local rerun.
  Authority is limited to offline changes and tests; no host configuration,
  Podman, production dispatch, patch application or readiness bypass.
- **Queue.** Reconstruct task creation, worker custody, reconciliation and
  existing contracts; implement bounded server-authoritative recovery,
  task-scoped operator access, safe worker-custody improvements and complete
  bounded history validation where the existing trust model permits; add
  frontend CI; test, independently review, repair and update verification.
  See [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md) and
  [verification](../verification/phase-13-verification.md).
- **Frontend CI.** Added a separate Ubuntu 24.04 job using setup-node pinned
  to its verified v4 commit, Node 22.22.1 and `npm ci`; existing jobs are
  unchanged. `cd web && npm run typecheck && npm test -- --reporter=dot &&
  npm run build` passed locally (58 tests). An initial command in the
  repository root failed because there is no root `package.json`; the
  corrected command above passed. The new job has not run on GitHub.
- **Creation recovery.** Schema v16 stores a session-scoped generation and
  pending task in the existing ledger; creation and acknowledgment are
  transactional and stale requests are fenced. The workbench now polls this
  authority rather than relying on tab storage. The integration tests exercise
  ambiguous responses, storage denial, cross-session access, same-key and
  different-key races and delayed requests. The v15 migration conservatively
  requires acknowledgment of the owning session's existing tasks; old-key
  exact replay remains valid, and delayed creation is generation-fenced.
- **Reconciliation access.** Inspection, evidence and decisions now require
  the owning session, exact project and session binding; replay is authorized
  before returning a stored decision. The UI requests read-only inspection
  with these bindings. Cross-session/project tests preserve the held slot.
- **Worker custody.** Task worker launches recheck owner authority while
  holding the worker lease. Expired pre-admission owners are fenced even
  without a browser command record; revocation does not finish a task while
  an owner is present. A retained task-bound pidfd and direct-child handle
  can verify exit/reaping and settle a pre-admission task without replay;
  missing handles and execution-stage custody remain fail-closed.
- **History validation.** Complete evidence and request history is scanned
  at at most 32 validated rows per pass (33 fetched including lookahead),
  with 128-KiB serialized-record bounds. Progress is transient,
  does not hold a transaction between passes, and restarts whenever SQLite
  reports a concurrent commit; the final version check and release share a
  write transaction. Canonical parsing rejects duplicate-key/tampered and
  incomplete records. Indexed claim/operation bindings and historical
  request/evidence-to-authorization bindings are rechecked. An untrustworthy
  historical response retains the slot. No history is deleted or
  permanently capped.
- **Adversarial repairs.** A traced query-plan test reproduced an unindexed
  claim-to-operation join, and corruption tests reproduced release with a
  missing claim binding and altered historical evidence. The indexed lookup
  and complete binding checks now refuse those cases. A cross-tab UI test
  reproduced selection of an old delayed create response after a newer
  generation; the workbench now rejects responses superseded by recovery
  state it has observed. These tests passed after repair.
- **Current evidence.** Python 3.12
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_production_tasks
  tests.test_task_reconciliation`: 65 passed before the custody/history
  changes; `tests.test_task_reconciliation`: 44 passed afterwards. The
  task/worker/API batch passed 128 before the added custody cases; four
  targeted custody cases passed subsequently. `npm --prefix web run typecheck`
  and `npm --prefix web test -- --run src/App.test.tsx`: 50 passed. The
  later `npm --prefix web run typecheck`, `npm --prefix web test --
  --reporter=dot` and `npm --prefix web run build` passed with 52 tests.
  The generated TypeScript schema was independently regenerated to a
  temporary file and compared equal. A broader Python run initially had one
  error in 316 tests because the mutual-TLS fixture lacked the new project
  parameter; its call sites were corrected and the broader batch then passed
  319 tests before the final history-binding changes. The subsequent
  reconciliation/transport batch passed 72, and the production API suite
  passed 27, including every NO-GO task action, before the final migration
  repair. Planner/reviewer/coordination/snapshot-journal tests passed 131.
  Four focused creation/migration race tests and the expanded legacy
  migration isolation test passed; the authority/API/distributed/OpenAPI
  migration batch passed 195, followed by the concurrent legacy race test.
- **Next action.** Finish the fresh focused security review, repair findings,
  update verification, and commit. Full local
  discovery requires separately approved trusted scratch ancestry. Real-host
  qualification and custody without a retained verifiable handle remain
  blocked.

## Phase 13F-E regression continuation — 2026-11-29T08:16Z

- **Baseline/scope.** Clean `main` at
  `f8c78ca6d1375426aa412a52241c4e394ec2e633`; offline verification only.
- **Scratch limitation.** A Python 3.12 `tempfile.TemporaryDirectory()` under
  `/tmp` failed `Directory(path)` with `filesystem_ownership_invalid`:
  filesystem ancestor untrusted. Full discovery previously failed with many
  Broker fixture errors, so it was not rerun with the same unsuitable scratch
  ancestry. No permission, host or Broker checks were changed.
- **Session limitation.** The current sandbox denied reading the Copilot
  session-state recovery checkpoint outside the checkout; a sandbox policy
  change is required to access it. Repository checkpoint and verification
  documents were available.
- **Evidence.** Python 3.12.3:
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_task_reconciliation
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
  tests.test_web_chat tests.test_broker_transport tests.test_index_worker`
  passed 302 tests. Expected fault-injection warnings appeared. The worker
  observation is local test evidence, not production isolation evidence.
- **Next action.** Resolve offline recovery/authorization and independent
  review gaps, then obtain separately authorized host qualification; no
  production or host operation is authorized here.

## Phase 13F-E task-view freshness — 2026-11-29T08:15Z

- **Baseline/scope.** Started from clean local `main` at
  `751cc7b993ce27efe6e55dab0adaf5ce72b4cd05`. Offline work only; host and
  production operations remain unauthorized.
- **Changes.** A static reviewer found independently polled list, detail and
  events could disagree on task versions. The workbench now tracks
  project-scoped high-water marks and immutable bindings, observes validated
  event/detail responses independently, marks stale views and disables stale
  controls. Missing previously listed tasks and task 404s clear the workspace;
  supported tabs broadcast local session invalidation without credentials.
  Auth initialization and successful logins are fenced against delayed
  cross-tab changes, old 401s cannot invalidate a newer local session, and
  late creation responses cannot select tasks after a project switch and
  report their originating project. Ambiguous creation persists the bounded
  original request/key before dispatch in tab-local session storage; login,
  session and CSRF expose a non-bearer server session binding; task reads
  and creation check it, creation before any controller action. The same session can recover after
  reload; a different session is blocked pending reconciliation. Ambiguous
  auth responses invalidate the local view and notify supported tabs; chat
  drafts are cleared and late draft writes are fenced. Session storage is
  neither principal isolation nor cross-tab deduplication or crash-proof.
- **Evidence.** A mocked latest-256 cutoff experiment initially appeared to
  reproduce an eviction, but review established the current authority caps
  all distributed tasks per project at 256; the experiment was removed.
  Python 3.12
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks.AuthorizationTests.test_project_task_capacity_refuses_new_tasks_but_allows_creation_replay`:
  one passed. A focused frontend test first reproduced both list/detail
  ordering races. `cd web && npm run typecheck && npm test -- --reporter=dot
  && npm run build` passed with 58 tests (earlier fixture failures were
  corrected before the successful rerun). Python 3.12
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_task_reconciliation
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation
  tests.test_web_chat tests.test_broker_transport tests.test_index_worker`
  passed 300 tests before the session-binding change. After it,
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_production_tasks
  tests.test_web_foundation tests.test_web_openapi` passed 35 tests.
  A later task/authority/reconciliation/foundation/OpenAPI batch passed 146,
  followed by 21 production API tests after task-read binding; the final same
  five-module batch passed 147. A static
  reviewer identified missed-session-change reads, unverified retry storage
  and incomplete response validation; these were repaired. A narrow recheck
  found missing storage could permit a new key after reload; retry now
  restores missing state before dispatch while the original is still held in
  memory. A further narrow recheck found a failed restoration still permits
  loss before reload; the UI now warns against reload and requires
  reconciliation, but cannot enforce it after loss. Reviewer model
  independence has not been verified.
- **Open work/next action.** Design authoritative recovery after lost browser
  storage and reliable cross-tab identity isolation before offline
  acceptance. The binding is not authentication and cannot prove complete
  isolation; worker custody, exact cleanup, operator authorization, complete
  bounded history and host qualification remain open. No host operations are
  authorized.

## Phase 13F-E stale-page regression — 2026-11-29T07:37Z

- **Baseline/scope.** Started from clean local `main` at
  `6fc13064e0e3e2597ba00e3e6ccf23bacdef0d3b`; offline only, no host or
  production authorization.
- **Changes and evidence.** Added a stale-version event-page regression beside
  the existing foreign-page case. `cd web && npm run typecheck && npm test --
  --reporter=dot && npm run build` passed, 25 tests. It checks stale responses
  are rejected and controls remain disabled; no execution is dispatched.
- **Open work/next action.** The cross-login operator boundary, worker custody,
  bounded complete reconciliation-history validation, independent-model
  review and host qualification remain open. A focused reviewer assessed
  whether bounded history validation can preserve the existing tamper and
  recovery guarantees without a new ledger or permanent recovery cap. A
  Python 3.12/SQLite probe confirmed duplicate JSON keys are interpreted
  differently by `json.loads` (last key) and `json_extract` (first key);
  replacing the current historical check with a raw JSON expression index
  would therefore need additional independently reviewed safeguards. The
  focused static reviewer identified a possible versioned Python-projection
  index only under trusted Core/index custody, with migration and adversarial
  validation still required; it does not prove hostile same-UID isolation.
  No such index or recovery cap was introduced.

## Phase 13F-E supervision continuation — 2026-11-29T07:27Z

- **Baseline/scope.** Started from clean local `main` at
  `583e3edba5208039e982f282ef492fe6f618130e`. Offline changes only; no host,
  Podman, production or deployment authorization. See
  [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md) and
  [verification](../verification/phase-13-verification.md).
- **Changes.** Workbench event history now has bounded 200-event pagination,
  validates task identity and contiguous versions, and disables mutations
  while the selected page is unavailable. Reconciliation inspection now
  reports unresolved worker custody and revalidates whether evidence can
  actually release; new evidence does not claim releaseability when custody is
  unproven. Inspection GET is no-store. Schema v15 adds history indexes and
  inspection limits history to 50 records with explicit truncation; eligibility
  is not evaluated when earlier requests exist. Reconciliation samples and
  rechecks freshness after lock acquisition and before recording or settlement.
- **Evidence.** Python 3.12.3 task/API/reconciliation/OpenAPI:
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_task_reconciliation
  tests.test_production_tasks tests.test_web_production_tasks
  tests.test_web_openapi tests.test_web_distributed tests.test_web_foundation`:
  235 passed. Two later lock-contention and query-plan cases passed separately.
  `cd web && npm run typecheck && npm test -- --reporter=dot && npm run
  build`: passed, 24 tests. An earlier frontend test failed due to an overly
  broad mock-request assertion; it was corrected and the complete frontend
  command reran successfully.
- **Review and open work.** A focused static security review found the existing
  operator routes authorize any authenticated session for a known task ID;
  no project entitlement or separate operator role exists. Global discovery
  would expand cross-session/project access, so it remains unimplemented.
  Complete history validation on evidence/decision remains unbounded under a
  write transaction; the inspection limit is conservative, not a fix for it.
  The focused review found no new issue in its final recheck; the lock test
  observes `BEGIN IMMEDIATE` while a separate connection holds the write lock,
  but cannot prove the SQLite call actually slept. Independent reviewer model
  identity was not verified.
  Worker-custody proof and settlement, separately authorized cleanup under
  target drift, project-isolation review of operator routes, independently
  verified model review, full discovery and runtime qualification remain open.
  No live host evidence is implied.
- **Next action.** Complete the focused review of these reconciliation changes;
  design a trusted project/operator boundary and independent worker custody
  before enabling cross-session discovery or production execution.

## Phase 13F-E profile pin continuation — 2026-11-29T07:16Z

- **Baseline.** Continued from clean local commit
  `ace9ba8233fcd14038b41d3346b7fc7d8dd1d6e8`; no push or runtime authorization.
- **Changes.** Schema v14 pins image profile when new tasks are created;
  legacy records retain an unknown pin and fail closed. Profile drift blocks
  snapshot context and planner calls when observed, approval and admission.
  Matching creation replays survive target removal. Detail/approval UI and
  generated contracts expose the pinned profile.
- **Evidence.** Python 3.12.3:
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_task_reconciliation
  tests.test_web_openapi`: 107 passed.
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_distributed
  tests.test_web_foundation`: 104 passed. `cd web && npm run typecheck &&
  npm test -- --reporter=dot && npm run build`: passed, 22 frontend tests.
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_planner`: 40 passed.
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_web_chat
  tests.test_web_coordination tests.test_web_snapshot_journal
  tests.test_broker_transport tests.test_index_worker`: 122 passed.
  Task/API/reconciliation/OpenAPI/planner regression batch: 156 passed before
  the later review-retry and transactional cancellation changes. The same
  batch plus `tests.test_coding_agent_reviewer` then passed 191 tests before
  the final pre-admission cancellation-outcome fix, and 192 after it:
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_task_reconciliation
  tests.test_web_openapi tests.test_planner tests.test_coding_agent_reviewer`.
  Two focused unresolved-worker/cancellation tests subsequently passed.
  These are offline results, not host qualification.
- **Review and open work.** A focused static security reviewer found profile
  drift can prevent ordinary Broker cleanup after allocation; this is
  conservatively uncertain, not containment. Exact-allocation cleanup with
  separately authorized authority, worker-custody settlement, cross-login
  operator discovery, broader integration coverage, independent-model review,
  full discovery and runtime qualification remain open. No bypass or host
  action was authorized. Profile checks now precede planning attempts,
  validation and each planner query. Execution checks ownership, cancellation
  and live authority around model calls, including review retries, intelligence
  queries and context collection. Cancellation is resolved transactionally
  without releasing an unresolved worker. Checks are point-in-time; already
  in-flight requests cannot be recalled.
  An attempted full discovery with repository-local scratch was stopped after
  recognizing that Core fixtures must remain outside the checkout; its
  interrupted fixture was removed. It provides no full-suite result.
  The focused review rechecked the final cancellation-outcome fix and found no
  concrete regression; its unresolved-worker test gap was then covered locally.
- **Next action.** Design and review durable worker-custody proof and a safe,
  separately authorized exact-allocation cleanup path. Preserve the fixed
  production NO-GO while these are unresolved.

## Phase 13F-E lifecycle continuation — 2026-11-29T06:54Z

- **Scope and baseline.** The active user request and
  [13F-E design/API](../../milestones/phase-13/phase-13f-e-agent-tasks.md), [13F-B](../../milestones/phase-13/phase-13f-b-production-task-authority.md),
  [13F-C](../../milestones/phase-13/phase-13f-c-broker-transport.md), [13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md)
  and [single-host plan](../../milestones/phase-13/single-host-phase-13.md). Started this continuation
  at `4c6215ea02655537d0262e6a9f0cbe8915effc51` on `main`; prior starting
  checkout was clean. Offline only; local commit permitted, no push, no host
  changes, Podman, readiness bypass or client patch.
- **Changes.** Added authenticated, CSRF-protected production lifecycle API,
  bounded projections/events, explicit test-injected controller, idempotency
  records, workbench supervision and cancellation/recovery fencing. Ordinary
  initialization still refuses all task mutations and does not construct a
  Broker transport. Synchronized OpenAPI/TypeScript. See the design/API note.
- **Evidence.** See the current
  [verification report](../verification/phase-13-verification.md#phase-13f-e-lifecycle-api-and-workbench-increment--2026-11-29)
  for exact Python 3.12 and frontend commands, counts, failure and retry.
  Full discovery did not pass under the current scratch/fixture environment;
  deterministic-native CI and browser automation were not run.
- **Review and open queue.** Static focused reviewer findings prompted
  cancellation, recovery, provenance, shutdown and output fixes. There is no
  independently verified model review or real-runtime proof. An expired
  pre-admission owner and unresolved worker remain nonterminal; a recovered
  execution cannot be released on Broker evidence alone. A durable,
  independently enforced worker-custody and settlement protocol remains
  unimplemented. At this checkpoint, creation-time image-profile pinning,
  cross-login operator discovery and broader adversarial UI/API tests remained
  open; profile pinning is addressed by the continuation above. No GO decision
  for production or claim of finished offline milestone.
- **Next action.** Design and review worker-custody proof and recovery
  settlement without trusting a same-UID-replaceable lease, then add
  deterministic adversarial tests and revalidate the lifecycle. Host inventory
  and the first disposable task require separate exact-scope operator approval.

## Phase 13F-E Agent Task API and workbench — 2026-11-29

- **Scope.** The user's Phase 13F-E request is authoritative alongside
  [13F-B](../../milestones/phase-13/phase-13f-b-production-task-authority.md),
  [13F-C](../../milestones/phase-13/phase-13f-c-broker-transport.md),
  [13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md), and the
  [single-host plan](../../milestones/phase-13/single-host-phase-13.md). Offline work only; local commit,
  no push, no host changes or Podman, and no readiness bypass.
- **Starting state.** Clean `main` at
  `5e43800e6de5a3d64913f62e2a46335c08f189a9`.
- **Changes.** Read-only capability and session-scoped production summary
  APIs, bounded polling and unsent project/snapshot/goal draft; no mutation or
  execution endpoint. Fixed a reproduced image-profile approval-binding
  defect, including the admission race. Contract and details:
  [13F-E](../../milestones/phase-13/phase-13f-e-agent-tasks.md). Existing older approvals fail closed.
- **Evidence.** Python 3.12.3:
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_production_tasks
  tests.test_web_production_tasks tests.test_broker_transport
  tests.test_task_reconciliation tests.test_web_openapi`: 101 passed.
  `.venv-3.12-ubuntu/bin/python -m unittest tests.test_index_worker`: 27
  passed. An earlier affected Core/web batch passed 271 tests. `cd web && npm run
  typecheck && npm test -- --reporter=dot && npm run build`: passed, 13
  frontend tests. `.venv-3.12-ubuntu/bin/python -m unittest discover -s
  tests` during development: 1,122 run, 36 failures, 288 errors, 4 skips;
  failed Broker/quota modules include fixtures rejecting `/tmp` ancestry as
  untrusted. No checks were weakened, and scratch was not relocated.
  Deterministic-native CI was not run locally.
- **Review.** Static `SynAI Security Reviewer` found hung polling (fixed and
  tested), session-expiry task discovery, and missing creation-time profile
  pin/presentation. The latter two remain open. The follow-up found no new
  demonstrated issue in the profile admission race fix. Independent-model
  execution and real-runtime review were not verified.
- **Queue.** Offline API creation, preparation, approval, execution,
  cancellation, events and bounded detail/results remain unimplemented;
  full workbench supervision, recovery, operator discovery, integration
  tests and full security review remain open. Runtime qualification and
  exact host approval remain external. Production Broker and Agent Tasks:
  **NO-GO**.
- **Next action.** Design the authenticated mutation and execution
  coordination against existing owner leases, state, approvals and recovery,
  with fail-closed production wiring and explicit test-only dependencies.

## Phase 13F-D exact-allocation reconciliation — 2026-11-29

- **Authority and scope.** This run follows the user's Phase 13F-D request.
  It covers offline development and deterministic tests only. Commit locally;
  no push. No host changes, no Podman, no containers, and no readiness change.
- **Starting point.** Started from `15636ec`. CI run 46217236916 is
  user-reported green.
- **Implemented.** See
  [verification](../verification/phase-13-verification.md#phase-13f-d-exact-allocation-cleanup-and-operator-reconciliation--2026-11-29)
  and [Phase 13F-D](../../milestones/phase-13/phase-13f-d-reconciliation.md).
  - `synai/broker/reconciliation.py`.
  - Broker `reconcile`, registry ledger and exact-ID runtime cleanup.
  - Core `TaskReconciliationService`, `release_after_verified_removal`, the
    mTLS `reconcile` exchange, DB v13, and the operator routes.
  - **Revision:** the routes are now wired into the running Core through
    `create_broker_control_app`. Under NO-GO: read-only inspection, audit and
    `retain`. Evidence requests are refused as unqualified and every release
    is refused. The mTLS transport stays unreachable from routes and the CLI,
    and removal needs a separate default-off authorization.
- **Tests this run** (Python 3.12.3):
  - Broker reconciliation: 27.
  - Core reconciliation: 20.
  - Affected Broker suites: 147 OK.
  - Affected Core and web suites: 242 OK.
  - Full discovery: 1,112 run. The only failures are the 14
    `/tmp`-ancestor sandbox-blocked Broker/quota modules, and all 425 of
    those tests pass with `TMPDIR=<repo>`.
- **Revision tests** (Python 3.12.11):
  - Core reconciliation: 28 OK.
  - Affected Core and web suites: 269 OK (`test_task_reconciliation`, `test_broker_transport`, `test_production_tasks`, `test_web_distributed`, `test_web_foundation`, `test_web_openapi`, `test_web_coordination`, `test_web_snapshot_journal`, `test_web_chat`).
  - Broker reconciliation (`TMPDIR=<repo>`): 27 OK.
  - Full discovery: 1,118 run. The only failures are in the 14 known
    sandbox-blocked modules.
  - Six wiring mutation checks, each of which makes a test fail.
  - Wiring review: L1–L3 (low) fixed; re-check all three fixes confirmed with no new issue; two informational notes (a reused app object keeps its closed transport and fails safe as `broker_transport_closed`; cancellation during `close()` can still skip lock release, as before).
- **Review.** `SynAI Security Reviewer` (static, single model) plus a
  re-check. M1, L1–L3 and both re-check gaps are fixed with mutation-checked
  regressions. No critical or high findings.
- **Status.**
  - Offline milestone: **implemented and tested**.
  - CI: **pending** (not pushed).
  - Production Broker and Agent Tasks: **NO-GO**.
- **Open.**
  - Real Podman removal proof.
  - Host isolation qualification.
  - Real deployed peer-certificate identity.
  - A Broker tombstone for unknown tasks.
  - Injecting the qualified Broker transport and pinned identity after host
    qualification, and the Agent Task API/UI.
- **Next action:**
  1. After an operator-authorized push, confirm CI.
  2. Host isolation qualification (needs operator approval).
  3. Connect the authenticated Agent Task API/UI.

## Phase 13F-C mTLS transport — 2026-11-29T02:10Z

- **Authority and scope.** This run follows the user's Phase 13F-C request. It
  covers offline repository development and deterministic integration tests
  only. Commit locally; no push. No host, container, readiness or UI changes.
- **Starting point.** Started from a clean `main` at `f4b103f`. CI run
  46209359062 is user-reported green.
- **Implemented.**
  - `synai/web/broker_transport.py` (`MutualTLSBrokerTransport`,
    `BrokerTransportConfig`).
  - `synai/web/credentials.py`.
  - Adapter `BrokerTransportInterrupted` and issued-only local fails.
  - `record_operation_state(expected_states=...)`.
  - Production authority wiring in `synai/web/broker_control.py`
    (`SYNAI_CORE_BROKER_EXECUTION_TARGETS`).
  - Fixed a real defect: `synai/broker/core_client.py` never presented the
    Broker client certificate under httpx 0.29.
  - Tests: `tests/test_broker_transport.py` (22) and one F1 regression in
    `tests/test_production_tasks.py`.
  - Design: [Phase 13F-C](../../milestones/phase-13/phase-13f-c-broker-transport.md).
- **Tests this run** (Python 3.12.3). Transport: 22 OK, repeated 4 times.
  Affected modules: 236 OK. Full discovery: 1,063 run, with failures only in
  the 13 known sandbox-blocked modules (same as HEAD). Details:
  [verification](../verification/phase-13-verification.md#phase-13f-c-production-core-to-broker-mtls-transport--2026-11-29).
- **Review.** `SynAI Security Reviewer` (static, single model) found F1–F4
  (low) and F5 (informational). F1–F4 are fixed and regression-tested; F5 is
  documented. The re-check raised R1 and R2 (low, fixed with regressions) and
  R3 (informational, documented). No critical or high findings. Ancestor
  ownership remains a host-qualification item.
- **Status.**
  - Offline protocol integration: **implemented and tested**.
  - CI: **pending**; not pushed.
  - Production Broker and Agent Tasks: **NO-GO**.
- **Next action:**
  1. After an operator-authorized push, confirm CI.
  2. Then exact-allocation cleanup and reconciliation (R2, prerequisite 4),
     offline.
  3. Host isolation qualification and the real-host mTLS handshake need
     explicit operator approval.

## Phase 13F-B closeout — 2026-11-28T20:10-05:00

- **Authority and scope.** This run follows the user's closeout request. It covers documentation, plus a narrowly justified fix for a defect the review demonstrated. Commit locally only; no push and no host changes.
- **Starting point.** Started from a clean `main` equal to `origin/main` at `8092e01`. The operator committed and pushed 13F-B manually after the previous session's commit and doc edits were refused.
- **CI.** [Run 46208511690](https://github.com/bswiat1218/SynAI/actions/runs/46208511690) on `8092e01`: `tests`, `deterministic-native` and `toolcache-trust-diagnostic` each concluded success, confirmed through the public API. The count of 1,040 tests with 31 skips is user-reported.
- **Status.**
  - Offline implementation: **completed**.
  - Repository CI: **verified**.
  - Real Broker transport: **not implemented**.
  - Host isolation: **not accepted**.
  - Production Agent Tasks: **not enabled**.
  - Broker and production sandbox: **NO-GO**.
- **Review and fix.** The deferred re-check of R1 and R3 was done directly; it was not an independent-model review. Both fixes are confirmed.
  - New finding C1: the runner budget ignored the Broker operation timeout. Fixed in `synai/web/task_lifecycle.py` with a regression in `tests/test_production_tasks.py`.
  - R2 remains an accepted blocker.
  - Details: [closeout review](../verification/phase-13-verification.md#closeout-review-this-run-2026-11-28).
- **Tests this run** (Python 3.12.3): `tests.test_production_tasks`, `tests.test_web_distributed` and `tests.test_web_snapshot_journal` passed, 182 tests OK. The C1 regression fails without the fix. Local full discovery was not re-run.
- **Next action:**
  1. Push the closeout commit after operator authorization, then confirm that CI passes on it.
  2. Then begin [first-task prerequisite](../../milestones/phase-13/phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites) 1: a read-only host inventory, which needs operator approval. Offline items 3–5 can proceed in parallel.

## CI worker interpreter trust correction — 2026-11-28T22:20Z

- Authority: user CI-correction request; started clean `main` = `origin/main`
  at `88386b1`. Local commit only; no push or host changes. Phase 13F-B is
  **not started** and is gated on both GitHub jobs passing.
- Cause (observed in the authenticated job log): ubuntu-latest =
  ubuntu-26.04 20261122.9; setup-python's preinstalled CPython 3.12.16 at
  `/opt/hostedtoolcache/Python/3.12.16/x64` was refused at `worker.py:64`
  (`sys.executable` identity); all 47 failures/errors are in
  `test_index_worker`. **Not yet observed:** owner, group, mode, symlink status
  and runner UID/GID, so which `_file_identity()` condition fired is unknown.
  Exact-tag build provenance (toolcache installed before `chmod -R 777 /opt`)
  points to world-writability. The parent-death failure is consistent with a
  secondary effect. Details:
  [correction](../verification/phase-13-verification.md#github-ci-interpreter-trust-correction--2026-11-28t2220z).
- Fix: CI `tests` venv from dpkg-owned Ubuntu 24.04 `/usr/bin/python3.12`
  with a trust preflight; a read-only `toolcache-trust-diagnostic` job that
  records the missing facts in the failing configuration; negative
  installation regressions; parent-death stderr diagnostics. Trusted editable
  mirror (3.12.3): worker 27 OK, related 223 OK, full discovery failures only
  in the 13 known blocked Broker/quota modules; the 777 mirror reproduces CI.
- **Next action:** after an operator-authorized push, read the diagnostic
  job's output and record the observed facts. If they contradict
  world-writability, re-diagnose before acceptance. Confirm both test jobs pass,
  then mark the worker **repository CI-verified**. Broker/production sandbox
  are **NO-GO**.

## Worker re-verification — 2026-11-28T21:37Z

- Re-ran worker commit `3465a70` under pyenv Python 3.12.11 (editable
  install): fault-fixture cases failed before readiness because the test
  fixture could not import `synai` under `-S`. Repaired the fixture only; see
  [re-verification](../verification/phase-13-verification.md#re-verification-and-fixture-repair--2026-11-28t2137z).
- Now: worker **26 OK** (3.12.11 and 3.12.3), related suites **223 OK**, full
  discovery 997 run with failures only in the 13 known blocked Broker/quota
  modules. Next action unchanged (below). Broker/production sandbox **NO-GO**.

## Hard-bounded index/context worker — 2026-11-28T21:25:30Z

- Authority: current worker milestone request; started clean `main` at
  `27af2e493359a3482ddfcf8fba515596290d31c2`. User reports corrected CI
  run 46187711895 passed Python/deterministic-native; logs not retrieved here.
  Local commit authorized; no push, host permissions/privilege change,
  Broker activation, container runtime or Phase 13F-B integration.
- Implemented: [worker contract](../../architecture/components/index-context-worker.md),
  `synai/intelligence/worker{,_entry,_protocol}.py`, exact-digest/availability
  hooks in the synchronous snapshot adapter, fixed process fault fixtures and
  `tests/test_index_worker.py`. Source capture and context run only in the
  limited child; Chat and production gates are unchanged.
- Newly executed Python **3.12.3**, SQLite **3.46.1**:
  `.venv-3.12-ubuntu/bin/python -B -m unittest tests.test_index_worker -q`:
  **24 OK**, 51.089 s. Maximum 500-file/64-MiB fixture:
  2.612 s wall, 2.399355 CPU s, 207672 KiB peak RSS, limits read back from
  the kernel, seccomp 2, exit 0 and direct child reaped.
  Earlier combined worker/intelligence/context/journal/distributed selection:
  **206 OK**, 91.794 s (before final review repairs).
  Final combined worker/intelligence/context and all web integration modules:
  **253 run, OK, 3 opt-in skips**, 118.898 s, including **26 worker tests**.
  Final maximum fixture: 2.565780735 s wall, 2.3763 CPU s,
  205120 KiB peak RSS, seccomp 2, clean exit and reap, with staging-table
  pages beyond 1 MiB in a >2-MiB Core metadata fixture.
- Separate-context static review found expansion-envelope relabeling,
  unresolved-close ownership loss and late cancellation; follow-up found
  failed-request digest publication and hashing after the last deadline check.
  Repaired with exact issued-envelope digests, retained owned cleanup handles,
  successful-only publication and final rechecks; focused regressions passed.
  Reviewer model identity/independence cannot be verified.
- Sandbox denied sealed-view/object fixture mutation. Did not retry these
  paths or change permissions; replacement tests use injected child
  observations. Actual sealed-path race testing needs operator sandbox-policy
  approval. Parent metadata/fsync I/O, uninterruptible kernel I/O, same-UID
  isolation, aarch64 and deployment qualification remain unproven.
- Full discovery ran once: **995 run, 40 failures / 299 errors / 4 skips**,
  144.711 s. The 13 known blocked Broker/quota modules account for 36 failures/
  261 errors. New worker cases exposed high-numbered IPC descriptors that
  `select()` cannot accept (4 failure/38 error entries); replaced all readiness
  waits with `poll()`, forced descriptors >1100 in a regression and revalidated
  all related tests. No second full run or individual blocked Broker retry.
  A parallel related-regression attempt stopped during bootstrap changes is
  not acceptance evidence.
- Final focused static follow-up found no remaining high-confidence blockers
  within scope. The local commit containing this checkpoint is the diff
  reference; exact SHA is in the user handoff. No pre-existing user work existed
  or was removed. `pip check` and `git diff --check` passed.
- Final installation repair ignores ambient checkout/build metadata, selects
  exactly one distribution under the fixed interpreter's `purelib` and uses
  an absolute entry. Rogue uninstalled metadata is tested. Removed optional
  `RLIMIT_FSIZE=1 MiB`: forced high SQLite staging pages failed with the older
  installed guard, while the final grown-metadata/maximum-snapshot fixture
  passes. Required controls unchanged; final narrow review found no blockers.
- **Next action:** independently qualify this exact worker commit in repository
  Python/deterministic-native CI after an operator-authorized push; then begin
  only a separately authorized Phase 13F-B task/approval adapter milestone.
  Use [the worker contract](../../architecture/components/index-context-worker.md), not synchronous snapshot
  capture. Broker/production sandbox remain **NO-GO**; full host and independent-
  model qualification remain outstanding.

## Snapshot recovery CI correction — 2026-11-28T19:47Z

- Authority: current user correction request and
  [verification addendum](../verification/phase-13-verification.md#snapshot-recovery-ci-correction--2026-11-28t1947z).
  Started clean `main`/local `origin/main` at
  `2d2b6231f27401098ea4e09c5a7802a4997dc385`. Local commit authorized;
  no push, host mutation, Broker activation, readiness change or index-worker
  work. This entry supersedes the preceding checkpoint's immediate worker
  recommendation; historical evidence below is unchanged.
- Changed: [snapshots](../../../synai/web/snapshots.py) (phase-sensitive exact
  inventory/length/digest checks, verified staging prefixes, quarantine for
  unrecorded empty entries, durable deletion inventory, descriptor content
  revalidation, journal-aware upload expiry);
  [database](../../../synai/web/database.py) (v11 nullable
  `recovery_contents_json`, concurrent-upgrade-safe migration);
  [journal tests](../../../tests/test_web_snapshot_journal.py), this checkpoint
  and the verification report. The local commit containing this entry is the
  diff reference; exact SHA is in the user handoff.
- Root cause established deterministically: shortened same-inode content
  skipped digest checks regardless of phase; missing sealed entries were
  accepted. Both new regressions failed before repair. The original
  unlink/recreate test passed locally; actual CI inode reuse is unproven.
- Newly executed on `.venv-3.12-ubuntu/bin/python` (3.12.3 / SQLite 3.46.1):
  `PYTHONPATH=tests ... -B -m unittest test_web_snapshot_journal
  test_web_distributed -q`: **140 OK**, no skips;
  `... -B -m unittest discover -s tests -p 'test_web*.py' -q`:
  **178 run, 3 opt-in skips**, no failures/errors;
  `... -B -m unittest discover -s tests -q`: **971 run, 670 passed, 36 failures,
  261 errors, 4 opt-in skips**. Re-verified on system `python3.12` 3.12.11
  with identical counts; old-source regression evidence is in the addendum. All failures/errors are in the 13 documented
  Broker/quota modules on restricted `/tmp`; none in affected modules.
  `pip check` and `git diff --check` passed. Exact preliminary failures,
  crash boundaries, regressions and limitations are in the addendum.
- Fresh separate-context static security review found journal/upload expiry
  could destroy partial-write verification sources. Reproduced source
  deletion, repaired expiry and revalidated recovery/accounting. Independent
  model identity and independent HEAD diff were not verified; do not claim
  independently verified model/runtime acceptance.
- Sandbox denied one sealed-directory move; no retry/workaround. Absent-root
  observation is mock-tested, not live move evidence. Operator policy review
  is required for that fixture-path operation. No guards were weakened.
- Outstanding: corrected GitHub Python + deterministic-native CI after
  operator push (reported preceding run 46180051806 failed Python);
  independent-model identity verification; legacy pre-v11 interrupted
  deletion/operator quarantine resolution; existing physical quota,
  same-UID race and power-loss/host qualification. Native workflow unchanged.
- **Next action:** after the operator pushes this local correction, inspect
  the exact corrected GitHub run and reconcile its evidence. Only after the
  correction passes required verification may engineering begin the
  supervised hard-bounded index/context worker. Production sandbox and A.5
  readiness remain **NO-GO**.

## Snapshot commit journal and storage accounting — 2026-11-28T19:30Z

- Scope: offline milestone from `37cdcc1` — crash-safe commit journaling,
  conservative byte/inode accounting, deterministic crash/concurrency/
  exhaustion tests. Local commit only; no push, host change, Broker
  activation, readiness change, index worker or Phase 13F-B.
- Changed: `synai/web/database.py` (schema v10, race-safe migration,
  `synchronous=FULL`), `synai/web/snapshots.py` (journal, recovery,
  accounting, view admission, backfill), `tests/test_web_distributed.py`
  (recovery/legacy tests, v10 downgrade helper), new
  `tests/test_web_snapshot_journal.py`, Phase 13 docs.
- Verified locally with Python 3.12.3 / SQLite 3.46.1: journal module 34 OK;
  journal + distributed 123 OK (after the revision that quarantines, rather
  than removes, a staging root created before its identity was recorded);
  29 non-sandbox-blocked modules 554 OK at `90d6520`
  (4 skips). Full discovery 946 tests with 297 failures/errors confined to
  Broker/quota-inspector modules on sandbox `tmpfs` (documented, unchanged
  code, not retried). Details and review findings:
  [verification report](../verification/phase-13-verification.md#crash-safe-snapshot-commits-and-storage-accounting--2026-11-28).
- Outstanding: GitHub CI for this commit after an authorized push; host
  qualification of physical storage bounds (dedicated volume/quota) and
  power-loss recovery; operator procedure for quarantined journals and
  legacy orphans and for staging roots quarantined by the mkdir-before-
  identity window; the begin() upload-directory pre-insert window.
- **Next action:** hard-bounded index/context worker — run
  `RepositoryIndex`/parsing for snapshot sources in a supervised child
  process with enforced CPU/time, memory (RLIMIT_AS), file-descriptor and
  output-size limits and preemptive cancellation (kill on deadline), reading
  only a pinned source view, returning bounded serialized results; keep
  Chat tool-free and do not start Phase 13F-B. NO-GO decisions unchanged.

## Python 3.12 CI reconciliation — 2026-11-28T17:44Z

- Scope: reconcile the pushed Python 3.12 migration and identify the next
  offline milestone. At reconstruction, clean `main` and remote
  `origin/main` both pointed to
  `ba02f679a83ca612b14620b28cc2397be817b04e`. Documentation-only local
  commit authorized; no push, sandbox reconfiguration, host mutation or
  Broker activation.
- GitHub Actions [run 46171604995](https://github.com/bswiat1218/SynAI/actions/runs/46171604995)
  completed successfully for that exact commit. The Python 3.12 `tests` job
  used Python **3.12.16** and ran **919 tests with 31 skips**. Authenticated
  logs show 27 native-fixture skips in that job were exercised by the
  deterministic-native job; the other four were opt-in container/Ollama
  tests.
- Every `deterministic-native` step passed with Python **3.12.3** and SQLite
  **3.45.1**: all Rust crates, VFS/fault **20+8**, protected-owner **7+11**,
  cross-language **26**, GCC analysis and ASan/UBSan **20+8**, without skips
  in those Python native selections. An unauthenticated log request returned
  HTTP 403; existing authorized access provided both raw job logs.
- Python 3.12 standardization is **verified at repository CI level**.
  Earlier local `/tmp` ownership/tmpfs failures remain historical sandbox
  limitations, not a reason to require another local run. Both jobs emitted
  non-failing Node.js 20 action deprecation warnings. CI is not evidence of
  the real host, protected-owner deployment or production readiness.
- Next offline milestone: make Core snapshot storage crash-recoverable and
  bounded by accounting for committed objects, uploads, staging and source
  views, including bytes, inodes and quarantined data. Start with a durable
  ownership journal and crash tests for interrupted snapshot publication;
  preserve unknown objects and existing fail-closed admission. Follow with
  a supervised index/context worker that has hard resource and cancellation
  bounds. Actual storage enforcement, runtime isolation, recovery and
  power-loss qualification require separately authorized host evidence.
- The [verification report](../verification/phase-13-verification.md#github-ci-reconciliation--run-46171604995)
  records sources and distinctions. The existing A.5 and host readiness
  decisions remain **NO-GO**.

## Python 3.12-only policy — 2026-11-28T17:32Z

- Scope: the requested Python 3.12 policy, CI and maintained development
  environments; starting `main` at `ca3c2a1cb1ff57fdba1c453f1531a4084294c26c`
  with a clean worktree. Local commit authorized; no push, Broker activation,
  host mutation, privileged installation or container execution authorized.
- User-reported GitHub Actions run 46167679282 passed four jobs; its Python
  3.12 job ran 918 tests with 31 skips. This is preserved as reported evidence,
  not a newly retrieved run.
- Existing `.venv/pyvenv.cfg` names pyenv 3.12.11, but its interpreter resolves
  to `/usr/bin/python3.14` and executes 3.14.4. The installed pyenv 3.12.11
  uses SQLite 3.46.1 but lacks extension-loading methods. Neither environment
  was modified. System C and SQLite headers are not visible in this sandbox.
- Policy/CI/fixtures and developer instructions now select 3.12.x. CI retains
  full discovery, all four Rust crates, VFS/fault/owner tests, compiler
  analysis, sanitizers and the no-skip cross-language gate.
- A separate Ubuntu-maintained CPython **3.12.3-1ubuntu0.17** environment at
  `.venv-3.12-ubuntu` uses dynamically loaded `_sqlite3` and SQLite **3.46.1**.
  A clean source-copy wheel install, `pip check`, imports of all direct and
  `uvicorn[standard]` dependencies, and the `<3.13,>=3.12` metadata boundaries
  passed. The pre-existing missing `LICENSE` and `NOTICE` files caused
  setuptools warnings; installation still succeeded. The original `.venv`
  and ignored build artifacts were not replaced.
- Sandbox-visible system headers were absent. Ubuntu-signed package metadata
  and package SHA-256 values were verified before extracting C/Linux/SQLite
  headers into disposable scratch; no host packages were installed. With
  `C_INCLUDE_PATH` pointing there, `make -C
  <scratch>/source/prototypes/sqlite-dirfd-vfs -B
  PYTHON=/home/luser/synai/.venv-3.12-ubuntu/bin/python test` passed **20 VFS
  and 8 fault tests**. From the same source copy, the `test_owner.py`
  discovery passed **7** and `SYNAI_REQUIRE_DIRFD_VFS=1 ... -m unittest -v
  tests.test_broker_registry_owner_vfs` passed **11**, without skips.
- The first standalone CPython **3.12.16** build embedded SQLite **3.54.1**
  and exposed extension loading, but the VFS run had **9 WAL errors in 20
  tests**. An isolated diagnostic reproduced `SQLITE_IOERR_SHMMAP`: SQLite
  passed `xShmMap` `extend=2`, while the prototype permits only 0 or 1.
  Its built-in `_sqlite3` also lacks the module-file identity used by a
  protected-owner test, and that build lacks `fcntl.F_ADD_SEALS` and
  `posix_spawn` session support. This is a distinct native-engine/build
  limitation, not missing extension-loading support; no gate was relaxed.
- Initial full discovery on that standalone build ran **918 tests, 22
  failures, 228 errors, 4 skips**. Most errors came from placing temporary
  storage inside the source checkout; the missing build capabilities above
  caused additional failures. A trusted sibling temp path and the dynamic
  interpreter passed 14 representative regressions plus all 21 supervision
  tests. The later local full-discovery result is recorded below.
- Rust's ABI crate passed its debug/release tests and checks. The native
  crate's debug run twice reported **54 passed, 4 failed**: its inventory
  fixture requires UID/GID 0 ancestors, but this sandbox exposes `/home`,
  `/home/luser` and the checkout as UID/GID 1000 and `/tmp` as 65534.
  No permissions, identities or trust checks were changed. The later GitHub
  CI run passed the required Rust and cross-language checks.
- GCC `-fanalyzer` passed for all three VFS C sources. The ASan/UBSan build
  passed **20 VFS and 8 fault tests** with leak detection disabled, then the
  ordinary native binaries were rebuilt in scratch. One fixture-harness
  Rust test hit the Unix socket path-length limit in the first long source
  copy; all **21** passed in both debug and release from a shorter copy.
- Final targeted Python 3.12 discovery passed **146 tests**, including
  snapshot, repository-index, integration and Broker authorization cases.
  Full discovery using the current sandbox's `/tmp` ran **919 tests: 36
  failures, 261 errors, 4 opt-in skips**. All 261 errors rejected untrusted
  filesystem ancestry; failures include the same refusal and Rust fixture
  startup refusal. The cross-language gate ran **26 with 20 failures**, no
  skips, because `/tmp` is untrusted. The prior 355-test focused run's single
  watchdog timing failure passed alone without concurrent Rust builds.
- `/tmp` is tmpfs, while the VFS requires ext-family storage. The final
  sanitizer CI block therefore failed at VFS setup in `/tmp`; the earlier
  ext-family 20+8 sanitizer pass predates the new CI guard. No temp,
  ownership or VFS security requirement was bypassed. The current sandbox
  scratch policy prohibits reusing the earlier checkout scratch path.
- CI now rejects optimized Python and missing fault tests, and its sanitizer
  runner enforces minimum test counts and zero skips. Actionlint, interpreter
  preflight positive/negative controls and sanitizer runner positive, empty,
  insufficient-count, skipped and missing-extension controls passed. A
  focused read-only review found no further actionable issue; independent
  model identity and an independent HEAD comparison were not verified.
- The former repository-verification rerun request is superseded by the
  passing GitHub CI reconciliation above; local constraints remain recorded
  as historical observations. Detailed commands, skips and limitations are
  in the [verification report](../verification/phase-13-verification.md#python-312-only-policy-migration--2026-11-28);
  historical results and the A.5 NO-GO remain unchanged.

## CI regression at db3a51b — 2026-11-28T16:53Z

- Scope: repair the publication-sync test only, from clean `main` at
  `db3a51b82c489f4959b7ae5aa541f643bafe6492`. No production snapshot change,
  native-check removal, host mutation, execution activation or push.
- Public API confirmed run 46160277665 failed its three Python jobs and
  passed deterministic-native. Raw logs returned HTTP 403; the operator's
  916/one-failure/31-skip counts are attributed, not newly retrieved.
- Reproduced the wrong first-sync lookup with an additional real staging-root
  fsync. The test now checks the sealing-to-publication interval and post-rename
  parent sync. Added positive earlier-sync and negative root-first controls;
  the latter checks both view and snapshot publication.
- Targeted three-test selections and full affected modules (102 tests) passed
  on Python 3.12.11, 3.13.5 and 3.14.4. The initial 3.13 selection had three
  import errors because `cryptography` was missing; a disposable venv with
  declared dependencies was created only after that failure.
- Full grouped discovery on 3.14 ran 918 tests, no failures/errors, four
  explicit container/Ollama skips. Full 3.12 and 3.13 each ran 918 with
  three failures, zero errors and four skips. Their unchanged Broker tests
  require SQLite extension loading (absent on both pyenv builds) and one
  two-second fixture failed its entry wait. All Core/general tests passed.
  Commands and results are in the
  [verification report](../verification/phase-13-verification.md#ci-publication-sync-regression-at-db3a51b--2026-11-28).
- Final diff review and whitespace check passed. The local commit containing
  this checkpoint is titled "Check snapshot sync ordering at publication";
  its SHA is in the user handoff. No push. Disposable validation scratch
  artifacts are cleaned after evidence recording.
- Next: after operator push authorization, run `git push origin HEAD:main`
  and verify all three remote Python jobs plus deterministic-native. Do not
  replace missing interpreter support with test skips or runtime bypasses.
  The snapshot-commit orphan review,
  physical accounting, hard worker bounds, independent review and real host
  runtime/power-loss acceptance blockers remain unchanged. A.5 remains NO-GO.

## Single-host reassessment — 2026-11-28T03:02Z

- Scope: the user's single-host completion request; clean `main` at
  `6ffffa5c5e362602dc1faf8f827092b9e514aa3f`, no pre-existing local changes.
  Local commits permitted; no push, host mutation, container run or privileged
  action authorized. Earlier checkpoint sections below remain historical.
- Authenticated GitHub logs confirm run 46099909816: each Python job ran 841
  tests with 31 skips; current-source VFS/fault/owner and sanitizer results
  passed. See the [verification report](../verification/phase-13-verification.md#latest-ci-reconciliation--run-46099909816-2026-11-28).
  The A.5 production matrix remains NO-GO.
- Read-only sandbox observations: hostname `home-server`; Podman and snap
  LXD/LXC executables exist, but `/run/user`, `/sys/fs/cgroup` and snap sockets
  are not visible, so their effective host runtime state cannot be qualified
  here. Version attempts failed without executing a container. The previously
  documented host state is historical, not a fresh host acceptance.
- Active work: document a separate single-host acceptance target and the
  dependency-ordered F-B/integration path; test the existing 26 Python-to-Rust
  compatibility cases in the native CI job without changing runtime gates.
  Next: run the selected fixture tests and finish the task-flow assessment.
- Continuation: grouped full Python discovery passed 843 tests with four
  opt-in skips (444 Core/general and 399 Broker/fixture tests) before the
  next repair. A separate snapshot reviewer found that an unmanifested view
  file could enter the index, a view could change between verification and
  indexing, and FIFO substitution could block a read. Reproduced all three;
  implemented manifest-bound captured indexing and nonblocking file opens.
  Six focused checks and 109 snapshot/index/context/planner tests passed.
  Grouped discovery ran 848 tests, OK with four opt-in skips (the unaffected
  Broker group preceded the final snapshot directory-count correction); the
  new CI compatibility gate separately ran 26 tests with no skips. Follow-up
  source review found remaining view-identity, capture-resource/cancellation,
  expiry, mutable-result and accepted-template indexing gaps. This is not
  evidence of an accepted same-UID isolation boundary. Next: reproduce and
  repair directly coupled findings where feasible, revalidate, and obtain a
  focused review before the requested local commit.
- Continuation at 2026-11-28T03:46Z, same HEAD, task files uncommitted:
  the index pins and rechecks its view descriptor, checks snapshot availability,
  returns independent query records, includes approved templates and reports
  bounded/incomplete syntax capture. Focused snapshot/index regressions ran
  51 tests and context/planner regressions 66 tests, all passed on Python 3.14;
  all 117 passed on Python 3.12 and 22 index tests passed on Python 3.13.
  Grouped discovery ran 856 tests, OK with four opt-in skips (457 Core/general,
  399 Broker/fixture). The Core/general group and 26-test cross-language
  no-skip gate also passed on Python 3.12. Web typecheck, 10 unit tests and
  build passed; three browser tests skipped because Playwright Chromium was
  unavailable. A follow-up security review is in progress.
  Cancellation and duration checks cannot preempt `ast.parse`, individual
  tokenizer operations or blocking filesystem calls; a supervised index/context
  worker or equivalent hard bound remains necessary before F-B trusts it.
  Next: incorporate the focused review, finish evidence, revalidate the
  historical matrix and create the requested local commit. No host sandbox
  has been accepted.
- Follow-up at 2026-11-28T04:03Z: security review found syntax-record
  amplification, retained-byte undercount, intermediate-directory
  replacement, publication/expiry race, uppercase Python omission and
  unstructured missing-object errors. The
  applicable tests reproduced these; syntax record/name budgets, retained
  accounting, directory-chain rechecks, suffix handling and error mapping were
  repaired. View/staging accounting, crash reconciliation, expiry/publication
  coordination and hard worker bounds remain open. The review agent failed
  after returning findings, so the latest repairs lack a fresh independent
  re-review. Final focused modules ran 126 tests on Python 3.12 and 3.14;
  final Core/general ran 466 on both with four opt-in skips.
- Final verification at 2026-11-28T04:08Z, base HEAD still `6ffffa5` with
  the task diff uncommitted: commit-time storage accounting also omitted
  expired retained snapshots. A regression reproduced the undercount; both
  admission and commit now count them, and exact-capacity tests pass. Final
  grouped discovery covered 865 tests: 861 passed and four opt-in skips.
  The 399-test Broker group preceded the last snapshot-only query fix and does
  not exercise that code; the 466-test Core group ran afterward on Python
  3.12 and 3.14. Web and CI-gate details are in the verification report.
  View/staging accounting, crash reconciliation, expiry/publication
  coordination, hard worker bounds and fresh independent re-review remain
  open. Next: independently review the fixes and finish the bounded
  worker/storage design before F-B; obtain read-only host inventory and exact
  authorization before any runtime acceptance. Do not activate F-B or a
  host sandbox.
- Continuation at 2026-11-28T04:18Z, clean starting HEAD `cf7e809`: reproduced
  expired-view publication and deletion of an unowned staging directory.
  Added transactional publication/expiry coordination and fail-closed staging
  conflict handling; four focused expiry, conflict, timed-expiry and separate
  process serialization tests passed. A schema-backed staging ownership journal
  and restart recovery are in progress. Logical view/staging accounting and
  hard worker bounds remain open; no execution gate or host setting changed.
  Next: finish and crash-test exact-owned staging recovery, then obtain a
  focused security review.
- Recovery continuation at 2026-11-28T06:12Z, HEAD `cf7e809`, with the
  snapshot/database/app/tests worktree and this checkpoint modified. The
  interrupted v7 migration assertion was fixed; crash, expiry and staging
  conflict cases passed before subsequent changes. Four commit ownership/
  concurrency checks passed after repairing collision and upload cleanup.
  An injected post-commit exception then reproduced loss of a committed
  object (one test, exit 1). A focused reviewer identified additional
  descendant-ownership, quarantined-record availability, commit-crash,
  expiry-recovery, lock cancellation, shutdown and directory-fsync risks.
  Review was read-only; separate-model independence was not established.
  Next: repair and test those directly coupled lifecycle defects, quarantine
  uncertain ownership without blocking unrelated work, then revalidate and
  record any remaining physical-accounting and same-UID limits. No host
  actions or execution activation are authorized.
- Recovery continuation at 2026-11-28T06:28Z, same HEAD, six modified files:
  v7-v9 migrations preserve existing records; newly created view, upload and
  snapshot entries have persisted identities and descriptor-relative cleanup.
  Expired/unconfirmed entries are quarantined with warnings; unknown root
  directories block new storage admission rather than permit uncharged crash
  copies. Known quarantined bytes retain logical reservations. Cancellation
  interrupts lock waiting, and shutdown waits for active cleanup. Injected
  ambiguous commits preserve data; process-death tests recover owned cleanup.
  Before the latest two tests, six focused integration modules ran **180
  passed** on Python 3.14 and 3.12; all web modules ran **110**, with **3
  opt-in skips**. Focused new cases subsequently passed. A reviewer follow-up
  is in progress. Next: incorporate its findings, rerun final-code focused
  and relevant regression suites, update the verification report and commit.
  No live sandbox, power-loss, physical quota or hostile-same-UID acceptance
  has been established.
- Recovery continuation at 2026-11-28T06:45Z, HEAD `cf7e809`, nine modified
  files: local review reproduced a cross-process upload-admission race and
  premature ownership release under repeated shutdown cancellation. Both
  repairs pass targeted tests; the second logs an injected cleanup failure
  and propagates cancellation only after physical completion. A reviewer
  returned the eight earlier findings but its follow-up failed with a
  provider HTTP 422 refusal, so no fresh independent re-review is claimed.
  Next: finish local diff review, rerun final-code focused and Core/integration
  suites, record results and commit. The sandbox denied the earlier session
  checkpoint; recovering its detailed commands requires policy access.
- Final-code verification: Python 3.14 snapshot/distributed and web-foundation
  modules ran **100**, all passed; Core/general discovery ran **514**, with
  four opt-in container/Ollama skips. Python 3.12 snapshot and related
  integration modules ran **193**, all passed. Commands, exit codes, prior
  reproductions and review limitations are in the
  [verification report](../verification/phase-13-verification.md#interrupted-snapshot-recovery-continuation--2026-11-28).
  Local diff review completed; the fresh independent re-review remains
  incomplete. Next: check the final diff and create the requested local
  commit, without pushing. The exact runtime blockers remain: unjournaled
  snapshot-commit orphans require operator review; view/staging bytes and
  inodes lack complete physical accounting; the index worker lacks hard
  cancellation/resource bounds; and the actual host sandbox, protected owner,
  containment, recovery and power-loss boundaries remain unaccepted.

- Updated UTC: 2026-11-28 (owner IPC/supervisor continuation; earlier update 00:47Z,
  session started 2026-11-27 23:56 UTC).
- Goal: all authorized Phase 13 work, not just A.5.
- Authority: [A.5's original 13-row matrix](../../security/phase-13f-a5-acceptance.md),
  [workspace decision](../../security/phase-13f-a5-workspace-architecture-decision.md),
  and the individual Phase 13 guides. This checkpoint is not an acceptance ledger.
- Authorization: PREAPPROVED_VM is conditional; no operator manifest supplied
  or repository approval file found. Class A only. No Podman, quota syscall,
  VM, persistent host service, host identity/permission/storage change or
  production activation. Owned disposable loopback fixture servers are Class A.
- Git at reconstruction: clean `main`, HEAD
  `e145c319aa3a4aca8c345699a958a1decf674641`, equal to local `origin/main`.
  No fetch/pull performed; remote tracking is not fresh remote evidence.
  No user modifications/untracked files at start. Local task commits allowed;
  no pushes, history rewriting or unrelated staging.

## Current-session evidence

- Ubuntu 26.04.1, x86_64 kernel 7.0.0-42-generic; shell CapEff=0,
  NoNewPrivs=1, Seccomp=2. Sandbox-visible ancestors `/`, `/home`,
  `/home/luser`, repository are owner UID 1000, modes 0755/0700/0700/0755.
  `/tmp` is UID 65534 mode 1777 and is not the Broker fixture base.
- `.venv/bin/python` resolves to `/usr/bin/python3.14`, executes 3.14.4;
  prefix is this repository's venv, base prefix `/usr`. `pyvenv.cfg` still
  describes pyenv 3.12.11. No environment replaced. `pip check` and imports
  of all declared runtime dependencies passed; SQLite 3.46.1.
- Rust 1.99.0/Cargo 1.99.0, GCC 15.2.0, Node 22.22.1/npm 9.2.0.
  Podman executable present, not invoked. No QEMU/virsh/Clang/sqlite3 CLI found
  on PATH. SQLite pkg-config metadata reports 3.46.1; actual system headers
  are masked, as the later compiler failure established.
- `TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B
  -m unittest discover -s tests -p 'test_broker_safety_transitions.py' -v`:
  **23 passed**, 0 failures/errors/skips, 37.396s. This reruns the historical
  baseline in this session, but remains deterministic sandbox fixture evidence.
- `make -C prototypes/sqlite-dirfd-vfs
  PYTHON=/home/luser/synai/.venv/bin/python test`: **19 passed**, 3.062s.
  Existing ignored extensions used; current rebuild/fault tests are blocked.

## Active queue

1. Available verification/repair work is checkpointed. Engineering commit
   `00d02300b6d292b58ac9fc31dc2b24b68343871c` is followed by the documentation
   handoff containing this checkpoint/report; final HEAD is in the user
   handoff. No push permitted/performed. Remaining source/acceptance work
   below is not declared complete.
2. BLOCKED: current-source SQLite build/probe, memory tooling and allocation/
   unlock/fsync failure injection need an allowed environment with actual
   system headers. Old extension tests cannot close this dependency.
3. DONE (Class A, not activated): `synai/broker/registry_owner.py`
   implements the owner domain IPC and the registry `storage_owner` split.
   `synai/broker/supervision.py` implements the crash-surviving supervisor.
   Tests: 27 + 21 passed. Grouped discovery on final code: 830 run, OK, 4 skips. Two
   reviewer rounds; fixable findings repaired. Evidence is in the A.5 section
   "Protected registry owner IPC and crash-surviving supervision (Class A)".
   Remaining gates:
   - LIVE_EVIDENCE_REQUIRED: owner UID, socket/key custody, the VFS inside the
     owner, cgroup v2 descendant containment, reboot/power-loss.
   - Independent review.
4. EXTERNAL_APPROVAL_REQUIRED / LIVE_EVIDENCE_REQUIRED: exact VM manifest and
   qualified storage, filesystem/quota identity, containment, runtime and
   recovery acceptance. No host identity/storage mutation or Podman fallback.

## Earlier review/repair checkpoints (superseded by final results below)

- Separate read-only `SynAI Security Reviewer` invoked for snapshot/VFS/owner/CI
  changes. This establishes a separate review invocation, not independent model
  identity or live acceptance. It found imprecise fsync fault tests, a combined
  addition/deletion count exceeding Core's 500-entry contract, finalization
  deadline gaps, overstated synthetic owner-response evidence, missing owner CI,
  and SHM logical growth without guaranteed backing allocation.
- Repaired snapshot count/deadline checks and fsync test boundaries; 21 focused
  tests passed. Owned preparation-worker offload/revocation tests were finalized
  subsequently. Fixed a pre-existing quota fixture's inode-reuse ambiguity by
  retaining its original disposable inode (not weakening quota validation).
- VFS source now calls `fallocate` under the existing growth lock before exposing
  each SHM region; the native probe checks backing blocks before mapped writes.
  **IMPLEMENTED_UNTESTED**: the sandbox exposes no `/usr/include`, `errno.h` or
  `sqlite3ext.h`. Actual current-source C build attempt failed. Do not retry via
  alternate paths, install host headers, or count old `.so` tests as new-source
  evidence. ASan/UBSan/analyzer and syscall/fsync fault injection are blocked.
- The retained `.so` predates this run (2026-10-14); SHA-256:
  `d7f4d4c9db5b06082551cdfceba7f62c9cdcf74c1d8974661dc6240f313922c5`.
  Baseline plus actual RLIMIT_FSIZE `pwrite` failure/rollback/crash tests passed
  20 tests before the new allocation probe. That is explicitly old-binary
  evidence, not acceptance of the changed C source.
- First full Python discovery used repository TMPDIR globally: 766 run,
  38 failures, 139 errors, 4 skipped, 202.596s. Most non-Broker failures are the
  intentional prohibition on storing Core/history data inside the source tree.
  Core authority plus agent tests pass with default TMPDIR/PYTHONPATH=tests
  (23 run, 22 passed, 1 skip). The complete union was subsequently run in separate
  fixture environments; no source guard or ownership bypass.
- Rust ABI 25 units/15 doctests, fixture 21 units, protocol 0 tests;
  debug/release builds, fmt and Clippy passed for all four crates. Native 58 units
  had 4 InventoryAuthorityUnavailable fixture failures in both profiles:
  sandbox ancestry is not root-owned. ABI C header integration is
  blocked by unavailable headers. Non-invoking link and native refusal
  integrations passed. See final report for corrected/final results.
- Frontend typecheck, 10 component tests and build passed. The earlier proxy
  setup failures were corrected with loopback-only fixture proxy exclusions:
  browser and integration suites passed 3 + 3 tests; actual Client Agent local
  pairing/presence/upload/restart/revocation and Uvicorn CLI tests passed.
  Existing browser disconnect/ASGI tracebacks retained as diagnostics.
  No VM/kernel/container acceptance collected.
- Remote read-only `git ls-remote origin refs/heads/main` verified
  `e145c319aa3a4aca8c345699a958a1decf674641`; no pull/push or config write.

## Blocked and unverified

- Every live A.5 row requires independently observed same-environment kernel,
  storage, identity, containment and recovery evidence. No such run authorized.
- Campaign 1 P1A failed authentication historically; P1B logical inventory is
  operator-reported without retained raw output. Stage A unaccepted. No LXD
  removal, host-security mutation or VM preparation authorized.
- The following remain unaccepted:
  - protected registry owner UID/custody, and the VFS loaded in the owner;
  - native trusted filesystem acquisition;
  - cgroup-contained physical supervision across reboot;
  - Podman created-copy/rootfs continuity.

  The offline owner/supervisor components are not activated. Fixture success
  cannot supply those authorities.
- Production Broker and later F-B/G execution/application remain NO-GO.

## Final deterministic checkpoint

- Complete grouped unittest discovery: 780 run, 776 passed, 4 optional skips,
  no failures/errors, 276.014s. Two later diagnostic tests added with Broker
  source unchanged; prepare module 12/12 passed, 29.688s. Final discovery
  counts 782: verified union 778 passed + 4 skipped, avoiding double counting.
- Final-sync tests rerun after restarted-registry cleanup: 2/2, 4.019s.
  Owner behavioral prerequisites: 7/7, 1.044s; not a protected owner.
- Final narrow separate error-surface source review: no high-confidence new
  finding; no independently executed tests/model-identity/live acceptance.
  Suggested Broker diagnostic negatives added; native repeated-unmapping
  failure and current-source memory safety remain unverified.
- Final wheel: 75 entries, Broker source bytes match engineering checkpoint;
  SHA-256 `61f9b98de6a2303f7ec21e1a547703ced6c9b232716a38df6686a5a6a7108a6a`.
  Initial wheel CLI probe wrongly assumed web --help was parser-only and
  failed exit 3; not accepted or retried with default configuration.
- Corrected explicit installed-wheel app-factory fixture: exit 0, 2.474s;
  health/readiness/login 200, isolated imports/byte equality and client parser
  help verified. No Web/Broker main called; no inference/Broker control.
  Owned child terminated/reaped after graceful shutdown, install/data removed.
  Two prior HOME/shutdown-exit harness assumptions retained as failed runs.
- Exact commands, failed attempts, root-owned native fixture failures, browser
  diagnostics, milestone inventory and evidence paths are in the consolidated
  report. No new acceptance ledger. CI recipe inspected, not executed remotely.

## Continuation from published `1c87b0e` (2026-11-28)

- Started from clean `main` at `1c87b0e`, equal to `origin/main`. Assisted mode,
  Class A only. Local commits only; publishing is left to the user.
- CI run 46095600898 (applies only to `1c87b0e`): all four jobs succeeded. The
  reconciliation is in the
  [verification report](../verification/phase-13-verification.md#ci-reconciliation-and-pinned-vfs-owner-addendum-2026-11-28).
- `d94bd60`:
  - VFS `munmap`-failure fix and fault build (allocation, unlock, `munmap`,
    fsync), plus CI wiring.
  - Pinned-VFS binding in `RegistryOwnerServer`, with sealed memfd loading and
    fail-closed behaviour.
  - Evidence and review are in
    [A.5](../../security/phase-13f-a5-acceptance.md#pinned-vfs-inside-the-owner-and-native-fault-coverage-class-a).
  - Local results: 11 owner-VFS, 82 focused and 841 discovery tests, OK
    (4 opt-in skips).
  - The C changes are IMPLEMENTED_UNTESTED until CI runs on a pushed commit.
- Campaign 1 Stage A: the first missing prerequisite is the operator's
  interactive, read-only P1A on `home-server`, plus a recapture of P1B, with
  raw output retained and hashed. See the note under the A.5 incident section.

## Next action after resuming

Once a commit at or after `d94bd60` is published, inspect its CI run. Confirm
that the `deterministic-native` steps compiled `dirfd_vfs.c` and
`test_faults.c` and ran the fault probe and suite, the analyzer, ASan/UBSan and
the owner-VFS tests with `SYNAI_REQUIRE_DIRFD_VFS=1`. Then update the A.5
section's status. Repair any compile, analyzer or assumption failure in the
fault tests.

Owner/supervisor activation needs an approved distinct owner UID and
cgroup/VM evidence. Campaign 1 needs the operator's P1A evidence. Re-read this
checkpoint, Git state and the authoritative documents. Neither this checkpoint
nor passing fixture tests supplies VM consent.

## Earlier "next action" (superseded)

Restore the permitted Class A native-build environment, then force-build and
fault-test the changed VFS/probe. After that, load the pinned VFS inside
`RegistryOwnerServer`'s registry. Owner/supervisor activation needs an
approved distinct owner UID and cgroup/VM evidence. Re-read this checkpoint, Git state and the authoritative documents;
neither the source checkpoint nor passing fixture tests supplies VM consent.

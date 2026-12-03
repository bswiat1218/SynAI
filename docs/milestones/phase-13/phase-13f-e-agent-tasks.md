# Phase 13F-E — Agent Task API and workbench

**Status: offline integration in progress; production execution NO-GO.**
The ordinary Core launcher never constructs a task controller or Broker
transport. This is a fixed refusal, not a feature flag or a host-readiness
measurement. Only controlled tests inject a controller and fake Broker.
Independent host qualification and deployment authorization are still required.

The latest [verification record](../../history/verification/phase-13-verification.md) classifies
Phase 13F-E as **not offline accepted**. Focused offline regressions and the new
frontend CI job do not replace trusted full current-commit discovery/native CI,
protected reconciliation-history anchoring or independently supervised custody.

**Update, 2026-12-01.** GitHub Actions
[run 46603698148](https://github.com/bswiat1218/SynAI/actions/runs/46603698148)
at `02c1ffa` was observed, through the Actions API, to have completed with
all four jobs successful (Python discovery: 1,347 tests, 31 skipped; native;
frontend; diagnostic). That is the full CI named above for that commit only;
changes made after `02c1ffa` have not been run. It is offline evidence.
Phase 13F-E remains **not offline accepted**: a verifiably independent
review, protected reconciliation-history anchoring, independently supervised
custody and stream-bound mTLS pinning are still open. See the
[verification record](../../history/verification/phase-13-verification.md#ci-observation-at-02c1ffa-and-documentation-restructuring--2026-12-01).
The statement above that changes after `02c1ffa` have not been run is
superseded by the 2026-12-03 update below.

**Update, 2026-12-03.** GitHub Actions
[run 47034633714](https://github.com/bswiat1218/SynAI/actions/runs/47034633714)
at `8aa8e1d` was observed through the Actions API with all four jobs
successful (Python discovery: 1,352 tests, 31 skipped). No `synai/` source
changed between `02c1ffa` and `8aa8e1d`. A bounded static review found F1, a
Medium defect: a later task was stranded because an earlier task's retained
worker custody was attributed to it. In the working tree, `SnapshotWorker.run`
now raises `worker_cleanup_unresolved` only for the task that owns the
retained custody and `worker_custody_held` for any other caller, which then
fails before admission as `failed/context_worker_failed`. Four
`RealWorkerTests` were added, including one for the admitted-task
intelligence-tool path (a re-review Low, now closed); focused fixture runs
passed (`RealWorkerTests` 8 OK; related modules 170 OK). The fix is not yet
run in CI. The static security re-review judged F1 fixed with no Medium
or higher findings. Classification: implemented; offline CI verified at `8aa8e1d`;
**not** independently security reviewed (same-model-family reviews only);
not host qualified; not production accepted. Phase 13F-E remains **not
offline accepted**. See the
[verification record](../../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03),
[project status](../../overview/project-status.md#phase-13f-e-classification)
and the [single-host qualification plan](single-host-qualification.md).

**Update, 2026-12-03, at `d510af6`.** The F1 fix above was committed as
`d510af6`, and GitHub Actions
[run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411)
succeeded at that commit (Python discovery: 1,364 tests, 31 skipped;
frontend; native; diagnostic). The sentence above "The fix is not yet run in
CI" is superseded. Classification unchanged apart from the commit:
implemented; offline CI verified at `d510af6`; **not** independently security
reviewed; not host qualified; not production accepted. Phase 13F-E remains
**not offline accepted**, and production execution remains **NO-GO**. See the
[verification record](../../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03).

## API contract

All routes require an authenticated browser session. Read responses are
`Cache-Control: no-store`; task records are scoped to their creating session
and logical project. Mutations additionally require the existing same-origin
and CSRF checks and either an idempotency key or the exact creation
acknowledgment identity. With ordinary initialization,
otherwise valid mutations return `503 production_broker_not_qualified`.

All task creation, recovery, task list, detail, event and mutation routes,
and operator reconciliation, also require
`X-SynAI-Session-Binding`, matching the current
authenticated session. Login, session and CSRF responses expose this
domain-separated session identifier; it is not a bearer credential and does
not replace authentication, CSRF or task authorization. A mismatch refuses
the request; for creation it occurs before the controller is activated.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/production-tasks/capability` | Admission/execution availability, refusal reason and qualified target summaries. |
| `GET /api/v1/production-task-creation` | Current session's creation generation and, if present, its exact pending task identity and request. |
| `POST /api/v1/production-task-creation/acknowledge` | Acknowledge the exact pending task and generation before another creation. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks` | Up to 256 bounded task summaries. |
| `POST /api/v1/logical-projects/{project_id}/production-tasks` | Create a supervised task bound to an authorized immutable snapshot, target, idempotency key and current creation generation. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks/{task_id}` | Validated plan, approval authority, progress and completed-only bounded result. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks/{task_id}/events` | Durable version-ordered events; `after_version` cursor, maximum 200 per page. |
| `POST .../{task_id}/prepare` | Request snapshot verification, routing and plan preparation. |
| `POST .../{task_id}/decision` | Explicitly approve or deny the exact pending plan digest. |
| `POST .../{task_id}/execute/reserve` | Durably reserve one execution key for the approved task without scheduling execution. |
| `POST .../{task_id}/execute` | Request admission using the exact reserved key; never replays dispatched work. |
| `POST .../{task_id}/cancel` | Record cancellation; cleanup may remain pending or uncertain. |
| `GET /api/v1/operator/production-tasks/{task_id}/reconciliation?project_id={project_id}` | Inspect reconciliation for the owning session and exact project. |
| `POST .../reconciliation/evidence?project_id={project_id}` | Request separately authorized Broker evidence. |
| `POST .../reconciliation/decision?project_id={project_id}` | Retain or, after complete validation, release an uncertain task. |

These are production lifecycle records, not the older informational `/tasks`
contract. Approval includes scope, immutable snapshot, model routes, plan and
authority digests, target, image, image profile, resources and expiration.
The existing authority rejects changes after approval; autonomous mode is not
accepted. New tasks pin the image profile at creation and refuse a changed
target before gathering context or planning. Schema v14 leaves the creation
profile unknown for pre-existing tasks rather than guessing it; those tasks
cannot be prepared or admitted and must be replaced with a new task. Old
approval records without the profile also fail closed. Preparation checks
authority before each planner snapshot query. Execution checks ownership,
durable cancellation and live authority around tool-loop model calls and
intelligence queries, as well as review-model calls and context collection.
These checks are point-in-time: an already in-flight model or worker request
cannot be recalled.

The reservation is session/project-bound, CSRF-protected, state-checked and
idempotent. The client must submit the exact displayed task state version;
Core checks it atomically before recording the approval ID, plan digest and
authority digest. An exact-key replay must use the original version.
Dispatch, restart recovery, owner acquisition and admission recheck the recorded
approval against the live one. The reservation event must precede the execute
event, both must belong to this task and neither may exceed its current state
version. Replanning or reapproval cannot reuse or successfully replay an old
reservation. Recovery does not run route/context work or revoke a replacement
approval for a stale queued request. Only one key can
reserve an approved task; a different key or an unreserved dispatch is
refused. Task details expose both
`execution_reserved` and `execution_requested`. For an approved task,
`execution_reservation_invalid` flags a missing, mismatched or untrustworthy
reservation; it is not a general readiness guarantee. The workbench explains
that a blocked task must be cancelled and replaced. A reservation by itself
does not cause restart recovery or admission to run the task. This separates a delayed
reservation response from a potentially delayed execution request: after
reload the workbench disables execution as soon as the durable reservation
is visible, and a component that unmounts while waiting for the reservation
will not dispatch. An ambiguous reservation may leave a task permanently
reserved even if no execution was sent; cancel it rather than reset or retry
the reservation, since a delayed dispatch cannot otherwise be excluded.
Previously committed execution commands without a reservation are not
recovered, admitted or reported as successful replays after this upgrade.
They remain visible as blocked and may be cancelled under the existing
custody rules; a later reservation cannot reactivate them. Reserved commands
remain eligible for the existing recovery rules.

Controller recovery resumes only requests known not to have acquired an owner,
serializes worker work, and classifies abandoned execution through existing
lease and reconciliation paths. Cancellation is durable and fences new
non-cleanup Broker work. Queued pre-admission cancellation can settle without
starting a worker only when the command and cancellation event generations
prove that no owner was acquired; the same proof repairs older queued
cancellations on restart. If a pre-admission owner expires or worker cleanup
is unresolved, the task stays nonterminal and fenced. A retained,
task-bound pidfd and direct-child handle can prove exit and reaping while
the worker lease is held, allowing a pre-admission task to be failed without
replay. The durable event records Core's observation; it is not an
independently held supervisor handle or independently verifiable proof after
the handles close. A missing handle, ambiguous restart or execution-stage
custody does not prove termination and remains blocked. Worker launches
recheck owner authority while holding the same lease. Unexpected runner errors
retain the owner fence; an expired owner cannot be silently replaced or
cleared until recovery classifies it. A synchronous worker call can still
hang outside independently bounded supervision; a missing retained handle
never proves absence. Likewise, Broker-only
evidence cannot release a task after execution-owner recovery or unresolved
worker cleanup. Existing reconciliation routes remain separately gated.
An uncertain Broker operation also prevents Broker inspection and cleanup;
it is not converted into termination proof by a second Broker instance.
An in-flight Broker inspection or removal additionally retains durable custody
across restart. New inspection and removal requests are refused until that
custody is independently resolved. Core may receive inconclusive removal
evidence, but the Broker does not mark its removal request settled. Rejected
pre-effect request identities are consumed and cannot be replayed.
This fence does not provide exclusive Broker-instance ownership or independently
retained custody across a crash. A rejected `prepare` is uncertain because
the Broker may already have allocated its slot, even if it reported a
pre-effect failure; Core retains its slot. A proven pre-dispatch transport
failure remains distinguishable. Broker claim expiry is rechecked after the
registry write lock, before committing its operation record, and again
after dispatch acquires the operation lock and before starting side effects.
The Broker registry also serializes ordinary operations against every other
claimed, running or uncertain operation for the same task, including across
instances sharing that registry. Dispatch holds its local task lock through
result publication and durable outcome recording. Cancellation and termination
refuse containment and workspace cleanup while another worker is unresolved:
otherwise a concurrent start could undo a stop. A separately supervised
emergency containment mechanism remains necessary. Monitor-initiated containment
attempts are recorded as effects and keep an ambiguous operation uncertain.
These fences do not independently prove a crashed worker has stopped.
Normal cleanup keeps its Broker operation running through physical root removal;
its completion and slot release are committed together, and a pending
reconciliation blocks that release. The cleanup result is published to Core
only after this physical release, so a recorded result cannot prematurely
prove custody. A restart quarantines pending slot releases instead of replaying
physical cleanup, recording uncertain custody atomically even for legacy
pending releases without worker records. Free-slot admission also checks
historical task custody; old-container inspection cannot overlap a new task
in the same slot. If recovery discovers that the slot has already been
reassigned, it quarantines the current allocation and records uncertainty for
both tasks before refusing runtime verification. These cases may require
independent operator recovery. Watchdog and recovery containment first
reserve an operation in the existing Broker ledger; they refuse to act if
another worker or reconciliation holds custody. Cancellation or an inconclusive
stop leaves that operation uncertain. If quarantine or custody cannot be
persisted, the Broker does not attempt an unfenced stop. This is not a
replacement for an independently supervised emergency stop. Completed internal
containment records remain in the Broker ledger but are not presented as
Core-issued claims; unresolved records remain visible and prevent release.
Free-slot state alone is not release evidence: unfinished tasks cannot use it,
and a new removal request cannot release an already-free slot again. Read-only
inspection is still subject to custody checks. Exact release must change one
matching owner/allocation row. Removed-container recovery requires a full
64-hex identity and trusted runtime evidence before and after the absence probe.
Normal cleanup and reconciliation recheck registry custody before further
runtime/file mutations; completion rechecks before and after termination.
These are point-in-time checks, not recall of an in-flight syscall. Recovery
may conservatively quarantine a legitimately reused slot; availability requires
reviewed allocation-scoped provenance or exclusive supervision, not a bypass.
Snapshot staging checks cancellation and its actual deadline between bounded
mutations and partial metadata writes. A check cannot recall a syscall that
has already begun; uncertain staging remains fenced and quarantined.
Target/profile drift after allocation can also prevent normal `remove`;
it must be treated as uncertain, not as proven containment. A separately
authorized exact-allocation cleanup path remains required. No original project
files are modified. Reconciliation inspection rechecks evidence against the
current release gates and explicitly reports unresolved worker custody; Broker
removal evidence alone cannot make such a task releasable. Inspection returns
the latest 50 requests and decisions, and evidence from those requests, with
truncation flags. When earlier requests exist, inspection does not evaluate
release eligibility. Release validates every request and evidence record in
passes of at most 32 rows, with at most 33 fetched including lookahead and a
128-KiB serialized-record bound. SQLite strings and rows are also limited
to 16 MiB during inspection, pending-request checks, recording-time history
checks and on the dedicated release-validation connection. This allows the
approximately 11.4-MiB maximum aggregate legacy task row produced by earlier
character-counted JSON limits; new task JSON is bounded by UTF-8 bytes.
Oversized corrupt values fail closed before SQLite can materialize its full
default-size value. Inspection limits operations and claims to 512 plus one
overflow check, bounds audit details, and validates pending requests using
the same canonical JSON rules. Schema v18 adds an indexed pending-request
lookup without truncating history.
Checks include canonical JSON and
request/evidence integrity. A pending pass returns
`409 reconciliation_history_validation_pending`; repeat the same decision
and key until it completes. Validation uses an idle connection without a
transaction between passes, restarts on any SQLite `data_version` change,
and checks the version again under the release write lock. Frequent unrelated
database writes or very large histories can prevent completion before the
existing evidence freshness window expires; the slot remains held. Up to
eight scans may be active, with a five-minute idle expiry checked on the next
decision or service shutdown; neither limit discards history or imposes a
permanent recovery cap. A busy scan returns
`503 reconciliation_history_busy` and may be retried. A restart loses scan
progress and begins again without repeating Broker cleanup. Claims are checked
using indexed operation identities, and missing or mismatched claim-to-operation
bindings prevent release. Claim checks accept at most 512 records and fetch
one extra to detect overflow; Core operations are checked in the reverse
direction even when failed or refused, and reported claim IDs and kinds must
be consistent. Authority and owner-expiration clocks are sampled after
the SQLite write lock is acquired. Evidence
freshness is checked after validation and again against the recorded receipt
at release. All legal SQLite evidence rowids, including nonpositive values,
are scanned. Earlier request and evidence bindings must also
match the task's pinned authorization; an earlier refused, unbound Broker
response can therefore block later release rather than being discarded. This
relies on the existing trusted Core/SQLite storage and SQLite's normal
commit/version semantics; it does not establish isolation against hostile
same-UID database writers. Complete removal of a request and its evidence
cannot be inferred from the remaining rows without an independently
protected history anchor; the existing storage boundary must prevent such
deletion or wholesale rewrite.

Results and diffs are bounded. A missing captured preimage is explicitly
marked incomplete, with a bounded postimage preview rather than an applicable
patch. Legacy diff completeness is unknown. Results are not exposed as
successful while a task is uncertain or cleanup is unproven.

## Workbench and limitations

The slate-dark Agent Tasks workbench is distinct from Chat. It offers project,
snapshot and target selection, an unsent local goal draft, validated-plan
review and supervised controls, durable progress, verification, repair,
review, result/diff and reconciliation inspection. It polls sequentially with
bounded request timeouts, rejects mismatched or stale identities/versions,
and disables actions during errors or under NO-GO. The project-scoped list,
detail and events share a version high-water mark; older views are marked
updating and stale task results and controls are not presented as current.
The events panel paginates in bounded pages of 200 and verifies task identity
and version continuity. Chat remains tool-free.

A missing previously listed task or a selected-task 404 clears the task
workbench and requires sign-in again. Browser tabs that support
`BroadcastChannel` also invalidate their local authentication view on a
login or logout in another tab; messages carry no credentials and grant no
authority. Ambiguous auth responses invalidate the local view and broadcast
where supported; session invalidation also clears unsent Chat drafts.
Broadcast delivery is not guaranteed. Task list, detail, event and
reconciliation reads include the expected session binding and invalidate the workbench on a
mismatch. This checks the cookie used by each request, not the current browser
cookie after an in-flight response; other application views are not covered.
It does not prove complete cross-tab isolation.

An ambiguous task-creation response is reported as unknown rather than
failed. Schema v17, retained in v18, atomically records the created task and one pending pointer
under the authenticated session's generation. The workbench reads this record
on reload and requires deliberate acknowledgment before a new creation.
Same-key exact replay returns the original task; concurrent different keys
within one generation admit at most one. After acknowledgment, delayed
different-key requests with the old generation are refused. Browser storage
is not required. If a request never reaches Core, its unsent goal cannot be
reconstructed after a tab is lost; a later generation still fences delayed
arrival. Creation is never automatically retried after an ambiguous response.
A successful response is checked against a fresh server recovery record
before selecting it; a different generation, task or authority is rejected.
This is a point-in-time check and cannot retroactively detect a later cookie
change. Mutations have bounded browser waits; a timeout reports an unknown
outcome, preserves the original creation identity, does not automatically
replay execution and allows a deliberate cancellation. Aborting a browser
request does not prove that the server did not commit it.

Migration cannot know whether an older task's creation response was received.
For each still-authenticated creating session, schema v17 conservatively
presents unacknowledged legacy tasks one at a time before admitting another
creation, including databases that had an earlier v16 schema. An existing
v16 pending pointer is presented first. Each acknowledgment advances the
session generation unless the maximum safe integer is already reached;
then existing pending and legacy records can still be acknowledged, but new
creation is permanently refused for that session. Another tab that observes
a different pending record at this exhausted generation may need a manual
reload to resynchronize. Replaying an old
acknowledgment cannot clear the next task. Exact old-key
replay still returns the original task. This can require reviewing historical
tasks that were already seen, but does not expose them to another session.
Migration requires the prior Core version to be stopped; an older writer
does not implement the generation/pending protocol. The generation is
mandatory at the authority boundary, and new creation is refused when it
cannot subsequently be advanced.

Opening another tab can rotate the shared session's CSRF token. A stale token
is rejected without mutation or automatic replay; reload the affected tab
and deliberately retry after checking recovery. Rotation may in turn make
another tab's token stale.

Task ownership is bound to the creating browser session. A new login cannot
discover the earlier session's tasks through the listing, even when the slot
remains held. Reconciliation requires that same session, its binding and the
exact project, including before replay or Broker write-ahead. There is no
cross-session operator recovery or separate operator role; global discovery
would enlarge access and is not provided.

The controlled integration and UI tests are not live-host proof. The unresolved
restart/execution-stage worker custody, exact-allocation cleanup under drift,
cross-login operator discovery, pre-dispatch mTLS reconciliation pinning,
full local discovery and independently verified review remain open; see
[verification](../../history/verification/phase-13-verification.md).

## First real task

After the offline control plane and its review are accepted, the next
milestone is separately authorized read-only host inventory and qualification
of Broker isolation, storage, identity, mTLS and exact-allocation cleanup.
Only after independent acceptance and separate authorization may a disposable
end-to-end coding task be attempted. See the
[first-task prerequisites](phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites)
and [single-host plan](single-host-phase-13.md). No host,
Podman, production or client patch operation is authorized here.

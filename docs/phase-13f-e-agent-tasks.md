# Phase 13F-E — Agent Task API and workbench

**Status: offline integration in progress; production execution NO-GO.**
The ordinary Core launcher never constructs a task controller or Broker
transport. This is a fixed refusal, not a feature flag or a host-readiness
measurement. Only controlled tests inject a controller and fake Broker.
Independent host qualification and deployment authorization are still required.

## API contract

All routes require an authenticated browser session. Read responses are
`Cache-Control: no-store`; task records are scoped to their creating session
and logical project. Mutations additionally require the existing same-origin
and CSRF checks and an idempotency key. With ordinary initialization they
return `503 production_broker_not_qualified`.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/production-tasks/capability` | Admission/execution availability, refusal reason and qualified target summaries. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks` | Up to 256 bounded task summaries. |
| `POST /api/v1/logical-projects/{project_id}/production-tasks` | Create a supervised task bound to an authorized immutable snapshot and target. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks/{task_id}` | Validated plan, approval authority, progress and completed-only bounded result. |
| `GET /api/v1/logical-projects/{project_id}/production-tasks/{task_id}/events` | Durable version-ordered events; `after_version` cursor, maximum 200 per page. |
| `POST .../{task_id}/prepare` | Request snapshot verification, routing and plan preparation. |
| `POST .../{task_id}/decision` | Explicitly approve or deny the exact pending plan digest. |
| `POST .../{task_id}/execute` | Request admission of the approved task; never replays dispatched work. |
| `POST .../{task_id}/cancel` | Record cancellation; cleanup may remain pending or uncertain. |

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

Controller recovery resumes only requests known not to have acquired an owner,
serializes worker work, and classifies abandoned execution through existing
lease and reconciliation paths. Cancellation is durable and fences new
non-cleanup Broker work. If a pre-admission owner expires or worker cleanup
is unresolved, the task stays nonterminal and fenced: no safe independent
worker-custody proof or settlement path is implemented yet. Likewise,
Broker-only evidence cannot release a task after execution-owner recovery or
unresolved worker cleanup. Existing reconciliation routes remain separately
gated. Target/profile drift after allocation can also prevent normal `remove`;
it must be treated as uncertain, not as proven containment. A separately
authorized exact-allocation cleanup path remains required. No original project
files are modified. Reconciliation inspection rechecks evidence against the
current release gates and explicitly reports unresolved worker custody; Broker
removal evidence alone cannot make such a task releasable. Inspection returns
the latest 50 requests and decisions, and evidence from those requests, with
truncation flags. When earlier requests exist, inspection does not evaluate
release eligibility; an explicit decision still independently validates the
complete durable evidence history. Metadata schema v15 adds history indexes.

Results and diffs are bounded. A missing captured preimage is explicitly
marked incomplete, with a bounded postimage preview rather than an applicable
patch. Legacy diff completeness is unknown. Results are not exposed as
successful while a task is uncertain or cleanup is unproven.

## Workbench and limitations

The slate-dark Agent Tasks workbench is distinct from Chat. It offers project,
snapshot and target selection, an unsent local goal draft, validated-plan
review and supervised controls, durable progress, verification, repair,
review, result/diff and reconciliation links. It polls sequentially with
bounded request timeouts, rejects mismatched or stale identities/versions,
and disables actions during errors or under NO-GO. The events panel paginates
in bounded pages of 200 and verifies task identity and version continuity.
Chat remains tool-free.

Task ownership is bound to the creating browser session. A new login cannot
discover the earlier session's tasks through the listing, even when the slot
remains held. The existing reconciliation route accepts a known task ID from
any authenticated session and can expose a richer operator view across
sessions and projects. There is no separate operator role or trusted project
entitlement; global discovery would enlarge that access and is not provided.
The existing operator routes must be reviewed against any project-isolation
requirements before deployment.

The controlled integration and UI tests are not live-host proof. The unresolved
worker-custody/settlement and exact-allocation cleanup paths, cross-login operator
discovery, broader UI/integration coverage, full local discovery and
independent-model security review remain open; see
[verification](development/phase-13-verification.md).

## First real task

After the offline control plane and its review are accepted, the next
milestone is separately authorized read-only host inventory and qualification
of Broker isolation, storage, identity, mTLS and exact-allocation cleanup.
Only after independent acceptance and separate authorization may a disposable
end-to-end coding task be attempted. See the
[first-task prerequisites](phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites)
and [single-host plan](development/single-host-phase-13.md). No host,
Podman, production or client patch operation is authorized here.

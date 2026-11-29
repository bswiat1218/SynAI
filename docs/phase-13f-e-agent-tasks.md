# Phase 13F-E — Agent Task API and workbench

**Status: incomplete.** This is an offline, read-only increment, not a
production Agent Task control plane. Broker execution remains **NO-GO**.

## Implemented API

Both routes require the existing authenticated browser session and return
`Cache-Control: no-store`:

- `GET /api/v1/production-tasks/capability` reports
  `admission_available: false`, `execution_available: false`, and
  `production_broker_not_qualified`. This is a fixed refusal, not a feature
  flag or a host-readiness measurement. Future enablement requires reviewed
  integration and actual qualification, not a configuration override.
- `GET /api/v1/logical-projects/{project_id}/production-tasks` returns at most
  256 bounded summaries from the production task table, filtered to that
  project and the creating session. It does not expose goals, plan contents,
  results, credentials, claims or Broker authority. These records are distinct
  from the older informational `/tasks` contract.

The workbench provides project and available-snapshot selection and an
unsent, in-memory goal draft. Creation is disabled. It polls the read-only
list sequentially, with an eight-second request timeout and a ten-second
retry delay; cross-project, duplicate and regressing/disappearing task
responses are rejected. An uncertain task is labelled as requiring operator
intervention and links to the existing authenticated reconciliation API.
The operator route can itself be unavailable without Broker control wiring.

Task ownership is currently bound to the creating browser session. A new
login cannot discover the earlier session's tasks through this listing, even
when the execution slot remains held. The existing reconciliation route
accepts a known task ID but there is no separately authorized operator
discovery surface yet. Do not equate that route's single-operator session
authentication with a separate operator role.

## Remaining offline work

The requested create, prepare, approval/denial, execute, cancel, events,
plan, result/diff and detailed progress API endpoints do not exist. The UI
does not yet display validated plans, approval context, step progress,
verification, repair history, review findings or results. Session recovery,
idempotent execution coordination, crash recovery, cancellation, bounded
output projection and operator discovery require implementation and tests.
The controlled API end-to-end tests, full adversarial review and independent
review of that future workflow remain outstanding. Browser Chat remains
tool-free.

The production approval authority now includes the configured image profile
in its authority digest. Previously a target's image profile could change
without invalidating approval. Records created before this correction have
the older digest and fail closed. Pending or approved work requires a new
plan approval; already admitted work requires conservative recovery and
operator reconciliation where applicable, not assumed cleanup. Creation-time
profile pinning and showing the profile in the future approval UI remain open.

## Real execution prerequisites

After completing the offline 13F-E control plane, the next milestone is
operator-authorized read-only host inventory and qualification of the
separate Broker's isolation, storage, identity, mTLS and exact-allocation
cleanup; only after those are independently accepted can a separately
authorized disposable end-to-end task be attempted. See the
[first-task prerequisites](phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites)
and [single-host plan](development/single-host-phase-13.md). No host,
Podman, production or client patch operation is authorized by this increment.

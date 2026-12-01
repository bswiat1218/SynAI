# Phase 13F-D — Exact-allocation cleanup and operator reconciliation

> **Milestone record (Phase 13F-D, 2026-11, with later custody corrections).** Current state: [project status](../../overview/project-status.md).

Status: **offline repository implementation with deterministic tests.**
Production Broker and Agent Tasks remain **NO-GO**. No host, Podman or real
container evidence exists for this phase.

The non-activated protected-owner IPC refuses both normal slot release and
reconciliation finish: an authenticated Broker peer can fabricate a cleanup
string, and no independently protected physical-custody proof is connected.
It also refuses peer assertions of completed workers, terminal container/task
states, readiness or container reservation while worker custody is unresolved;
authority deadlines use the owner's clock rather than the peer's. The exact
signed-request interface and quarantined-container binding are available, but
the slot stays held until that missing proof is designed and independently
accepted. Direct-registry test results do not prove this boundary.

When a Broker operation is `uncertain`, inspection is inconclusive and
removal is refused without touching the runtime or workspace. The registry
also refuses slot release for such an operation. This protects against a
second Broker instance treating another instance's possibly live worker as
terminated; it does not establish exclusive, crash-safe instance ownership.
The shared registry refuses another ordinary operation while a claimed,
running or uncertain operation is outstanding. Cancellation and termination
refuse containment and workspace cleanup until other worker custody is resolved:
an independently running start could otherwise undo a stop. A separately
supervised emergency-containment mechanism remains necessary.

An inspection or removal request holds durable custody until its evidence is
stored. Concurrent or later inspection/removal requests cannot supersede it.
An inconclusive removal can be returned to Core, but its Broker request stays
pending across restart; no new cleanup is permitted without independent custody
resolution. Requests refused before an effect still consume their identities,
so they cannot be replayed after the outstanding request settles.

Normal root release retains its running operation until the physical removal
finishes; the operation completion and slot release are atomic. Pending
reconciliation prevents that release, and Core receives the cleanup result only
after release. Restart quarantines pending releases
without repeating cleanup, and records an uncertain operation before
quarantining even a legacy pending release with no worker record. Quarantine
and that custody record commit together. Watchdog and recovery containment reserve an
operation in the existing registry before touching the runtime. Inconclusive
or cancelled containment remains uncertain, and unavailable quarantine or
custody authority refuses containment rather than guessing that no other worker
is active. Verified completed containment rows remain in the Broker ledger but
are omitted from the Core claim-bound operations list because they are not
Core-issued claims; unresolved containment remains visible and blocks release.
An independently supervised emergency stop is still required.

Slot reuse also considers the custody of historical tasks assigned to that
slot: a free slot cannot be allocated while their inspection or containment
is pending. Reconciliation refuses an old task if its slot now belongs to
another task. Recovery that discovers reassignment before old-container
verification quarantines the current allocation and records uncertainty for
both tasks before refusing runtime work. These conservative fences do not prove
the old worker has stopped and can require independent operator recovery.

A free slot is not proof of completed release for an unfinished task. A removal
transaction must update exactly one matching task/allocation/owner slot row;
otherwise it rolls back. A new removal request against an already-free slot
is refused rather than fabricating another release; inspection remains
available subject to custody validation. Inconclusive inspection retains its
pending custody, including an unresolved runtime child. Removed-container
recovery validates the full 64-hex identity and bound allocation/image/snapshot/
profile, and requires runtime trust both before and after probing absence.
Cleanup rechecks current registry custody before further runtime and per-file
mutations, but cannot recall a syscall already in progress. Safe, legitimate
slot reuse can still be conservatively quarantined on restart. Reviewed
allocation-scoped provenance or exclusive physical supervision is required
before relaxing that availability restriction.

**Transport regression:** a loopback test demonstrated that the old mTLS
exchange checked the Broker leaf after a signed removal had already reached
the peer. Real mTLS reconciliation is now disabled before dispatch until
stream-bound pre-dispatch leaf pinning is implemented and independently
reviewed. This supersedes earlier claims that the real exchange is ready.

## Purpose

A production task becomes `uncertain` when Core cannot prove what the Broker
did, for example after a timeout, a connection loss after dispatch, a
cancellation or a crash. Such a task keeps the global execution slot (see
[13F-B](phase-13f-b-production-task-authority.md)).

13F-D adds the only path that can release it: Broker-produced evidence that
the exact recorded allocation is gone, verified by Core and then accepted by
an explicit, authenticated operator decision. Every other outcome leaves the
task `uncertain` and the slot held. An uncertain task is never replayed.

## Components

| Component | Location |
| --- | --- |
| Versioned contract (request, evidence, `proves_release`, fence) | `synai/broker/reconciliation.py` |
| Broker reconciliation ledger (`broker_reconciliation_requests`) | `synai/broker/registry.py`, RPC ops in `registry_owner.py` |
| Exact-container observation and removal | `synai/broker/runtime.py` (`observe_recorded`, `remove_recorded`) |
| Storage release of quarantined roots (only after proof) | `synai/broker/quota_slots.py` (`clean_task_root(allow_quarantined=)`) |
| Broker service and route `POST /v1/tasks/{task_id}/reconciliation` | `synai/broker/app.py` |
| Core signing of requests (own issuer only) | `synai/web/broker_authority.py` |
| mTLS reconciliation refusal pending stream-bound leaf pinning | `synai/web/broker_transport.py` (`reconcile`) |
| Core verification, write-ahead, decisions, audit (DB schema v13) | `synai/web/task_reconciliation.py`, `synai/web/database.py` |
| Slot release after verified removal | `synai/web/task_authority.py` (`release_after_verified_removal`) |
| Operator routes | `synai/web/app.py` |

No second container ownership ledger exists. The Broker identifies the
allocation only from its existing protected registry row (task, allocation,
recorded container ID, ownership labels and slot), never from a caller-supplied
container name.

## Request

Core signs a `ReconciliationRequest` with the existing Ed25519 claim key. It
carries the issuer `synai-core:<deployment>`, `request_id`, `mode`
(`inspect` or `remove`), the task, allocation, snapshot and manifest digest,
image digest and resource profile, the reconciliation generation, issue time
and expiry (at most 120 s). The audience is bound to the allocation.

- Core signs only for its own issuer.
- Core allocates a generation strictly greater than the task's lease
  generation and every previous reconciliation request.
- The Broker verifies the signature with the existing Core claim public key,
  refuses expired, future-dated or replayed requests and non-monotonic
  generations, and records the request durably before any side effect.
- The Broker re-reads its own clock after acquiring the task lock, and the
  registry rechecks expiry after acquiring its write lock. Removal never
  begins after the request deadline (`reconciliation_request_expired`), and
  slot release rechecks the exact recorded request and its deadline under
  the write lock even if cleanup started earlier. Core rejects evidence
  observed or received after that deadline.
- The Broker rechecks deadlines before individual runtime and workspace
  cleanup mutations and before committing admission or release. These checks
  cannot cancel an already-running syscall or prove when a blocked commit
  completes; uncertain custody and storage remain quarantined.
- Normal cancellation and removal revalidate live Core lease authority and
  deadlines after blocking registry/runtime reads and before kill, removal or
  individual workspace deletions. Monitor-initiated containment is an effect,
  even when termination cannot be confirmed.
- Accepting a request installs a new fence,
  `reconciliation_fence(request_id)`. Any older claim or operation is refused
  with `stale_fence` afterwards. This also applies to inspect mode. The fence's
  preimage is public, so the registry refuses every claim whose fencing token
  carries the `synai-reconciliation:` prefix; no claim can satisfy the fence.

## Evidence

The Broker answers with sealed evidence (SHA-256 `evidence_digest` over the
canonical body, domain-separated). The digest gives integrity only;
authenticity requires an independently pinned mTLS connection. The Core
evidence verifier requires the peer identity to equal both the configured
Broker identity and the evidence's `broker_identity`; the Broker derives
that identity from its served certificate. This verification is exercised
with controlled test doubles, not an enabled real reconciliation transport.

Evidence fields: `schema_version`, `evidence_id`, `request_id`, `mode`,
`task_id`, `allocation_id`, `container_id`, `ownership_verified`,
`snapshot_digest`, `image_digest`, `resource_profile`, `broker_identity`,
`lease_generation`, `fencing_token_hash`, `operations` (operation ID, claim ID,
kind and state, at most 512), `task_state`, `slot_state`, `observed_state`,
`cleanup_outcome`, `error_code`, `observed_at` and `evidence_digest`. The
evidence is at most 128 KiB.

`observed_state`:

| Value | Meaning |
| --- | --- |
| `verified_running` | The exact owned container exists and is running. |
| `verified_stopped_allocated` | It exists and is stopped but still allocated. **Not** a removal. |
| `verified_absent` | The runtime positively reports the exact recorded ID absent. |
| `inspection_inconclusive` | The runtime answered but ownership or state could not be established. |
| `runtime_unavailable` | The runtime could not be queried. |
| `ownership_mismatch` | Recorded and observed identity or labels differ. |
| `cleanup_uncertain` | Removal was attempted and its outcome is unproven. |

`cleanup_outcome` is `not_requested`, `removed`, `never_created`, `refused`
or `failed`.

`proves_release` holds only when all of the following are true:

- the mode is `remove` and `ownership_verified` is true;
- `observed_state` is `verified_absent`;
- the outcome is `removed` with a container ID, or `never_created` with no
  container ID (the Broker's write-ahead ledger proves nothing was reserved);
- the Broker task state is `removed` and the slot is `released`;
- there is no error code;
- every operation is settled (`completed`, `failed_before_effects` or
  `reconciled`).

A bare runtime error, a missing registry row (`task_unknown`), a stopped
container, a user-supplied name or an unauthenticated assertion never proves
absence.

## Broker cleanup

In `remove` mode the Broker:

1. refuses if another operation is active or the lease or ownership cannot be
   trusted. Runtime answers count only while
   `reconciliation_runtime_trusted()` holds: storage roles currently
   verified, no unresolved child processes, and the restricted service
   identity. Otherwise the result is `runtime_unavailable`, because a Podman
   "missing" answer against unverified storage proves nothing;
2. terminates owned writers and confirms termination;
3. stops and removes only the exact recorded container, by ID and ownership
   labels, and re-observes it as absent;
4. cleans the task storage, including a quarantined root only after proven
   removal;
5. persists the outcome only when no operation has uncertain worker custody.

Any failure produces non-releasable evidence and keeps the allocation,
quarantine and request state durable across restarts. A restart never turns
uncertain ownership into absence. Unrelated containers and files are never
selected.

## Core verification

`TaskReconciliationService.request_evidence` refuses unless:

- the task is `uncertain`;
- there is no live owner;
- the Broker authorization matches the task;
- no issued claim is active;
- no unexpired request is in flight.

Core writes the request ahead of sending it. Transport errors, timeouts,
cancellation and crashes mark it failed and keep the task uncertain.

Evidence is stored with `releasable = 1` only if every check passes:

- exact binding (request, mode, task, allocation, snapshot, image, profile,
  generation);
- peer and Broker identity;
- freshness;
- `proves_release`;
- the expected fence;
- consistency with Core's durable claims and operations. Unknown or missing
  operations, an active claim, or a missing or substituted container ID are
  refused. Core records each Broker acknowledgement (the running mark) in
  `broker_claim_acknowledgements`. The record survives later revocation or
  uncertainty, so an acknowledged claim must be reported, and an acknowledged
  start rules out `never_created`.

A replayed `evidence_id` is refused.

## Operator workflow

All routes require the creating session, its `X-SynAI-Session-Binding` and
the exact `project_id` query parameter. Other sessions and projects receive
`404` for a known task ID. The POST routes also require CSRF and same-origin
checks. Every body requires `confirm_task_id` equal to the path task.

- `GET /api/v1/operator/production-tasks/{task_id}/reconciliation`. Read-only
  inspection of state, slot holding, authorization, unresolved operations,
  claims, requests, evidence, decisions, audit and `remaining_uncertainty`.
- `POST …/reconciliation/evidence` `{confirm_task_id, mode}` requests Broker
  evidence. A `remove` mode request is the separately authorized Broker
  operation with host side effects.
- `POST …/reconciliation/decision`
  `{confirm_task_id, evidence_id, decision: release|retain, idempotency_key}`.
  - `release` re-validates the stored evidence: it must be the latest request,
    unexpired (15 minutes), valid, bound to the authorization and
    conflict-free. Complete history is validated in bounded resumable passes;
    the release-validation connection caps SQLite strings and rows at 16 MiB,
    and oversized state retains the slot. The bound accommodates earlier
    character-counted task rows; individual history records remain limited
    to 128 KiB. Pending requests are canonically validated through an indexed
    lookup before another request can be sent.
    `409 reconciliation_history_validation_pending` means repeat the same
    decision and idempotency key, not another Broker cleanup. Only then does it atomically fail the task, close
    unresolved operations and the Broker authorization, and release the
    contract and slot.
  - `retain` records only an audit entry.
  - Decisions are idempotent per key. Reusing a key with a different decision
    is refused.

No route accepts a container name, shell command or force flag, so release
without acceptable evidence is impossible (`409`). Broker requests, outcomes,
final refusals and decisions are audited durably; intermediate history-scan
passes are not decisions.

**Reachability.** `create_broker_control_app` (used by `synai.web.cli` when
`SYNAI_CORE_BROKER_CONTROL=1`) installs `WebServices.task_reconciliation_builder`.
The builder constructs the service lazily over the *same* `CoreBrokerAuthority`
and `ProductionTaskAuthority` as the control listener. Behaviour by deployment:

| Deployment | Inspection | Fresh Broker evidence | Allocation removal |
| --- | --- | --- | --- |
| No Broker control, test mode, or no execution targets | `503 production_reconciliation_unavailable` | — | — |
| Launcher default (NO-GO) | Live, authenticated | `503 production_broker_not_qualified`, refused before the write-ahead | Refused |
| Injected mTLS transport | Live, capabilities disabled | `503 broker_peer_pinning_unavailable`, before the write-ahead | Refused |
| Explicit controlled test double + test identity | Live | Deterministic test only | Test only with explicit removal authorization |

While Broker readiness is NO-GO the launcher injects no transport:
`DisabledBrokerTransport` is used and `broker_identity` is `None`, so no
evidence can be requested, verified or used for release. The Phase 13F-C
transport stays unreachable from routes, the CLI and `broker_control.py`
(guarded by `test_transport_is_not_reachable_from_routes_chat_or_entrypoints`).

A transport can be injected only in code, and only together with a pinned
SHA-256 Broker leaf identity. The real mTLS implementation refuses both
inspection and removal until it can enforce that pin before dispatch.
Removal, the separately authorized Broker operation with host side effects,
also needs explicit authorization that defaults to off. These refusals happen
before the write-ahead, so they consume no generation and nothing reaches a
Broker.

The inspection view reports `capabilities` (`broker_evidence`,
`allocation_removal`) alongside `remaining_uncertainty`. The transport is
closed with `WebServices.close()`. The Chat and browser surfaces gain no
execution capability.

## Tests (deterministic, offline)

- `tests/test_broker_reconciliation.py`: Broker contract, registry, runtime
  and service; restarts; exact-ID and label checks; unrelated containers and
  files.
- `tests/test_task_reconciliation.py`: Core verification, adversarial and
  crash cases, idempotency and the operator routes. The successful recovery
  proves exact removal before the next task is admitted.
  `LauncherCompositionTests` boot the real `create_app` +
  `create_broker_control_app` composition. They cover:
  - the NO-GO read-only default, which retains the slot and blocks the next
    task;
  - a qualified transport without removal authorization, which cannot
    release;
  - an authorized exact-removal recovery that admits the next task and closes
    the transport;
  - no production authority, which returns 503;
  - fail-closed wiring validation.
- `tests/test_broker_transport.py`: loopback mTLS demonstrates and now refuses
  the pre-dispatch pinning gap, including an independently checked no-POST
  assertion and slot retention.

This is fake-runtime and protocol-integration evidence only.

## Known limitations

- A task unknown to the Broker, for example because prepare never arrived, is
  never releasable. A future Broker tombstone is needed.
- Core keeps no independent record of the container ID. A substituted ID in
  the *first* evidence for a task relies on the authenticated Broker's own
  registry check; later evidence must match earlier evidence.
- A start that Core dispatched but the Broker never acknowledged can be
  released only as `never_created`, from the Broker's write-ahead ledger.
- A successful reconciliation does not clear the Broker process's in-memory
  `recovery_incomplete`. A restart followed by `recover()` does.
- Real Podman removal semantics, host isolation, and the deployed peer
  certificate identity must still be qualified on a real disposable host with
  explicit operator approval.

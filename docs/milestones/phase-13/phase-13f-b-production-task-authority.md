# Phase 13F-B: production task authorization and Core-to-Broker adapter

> **Milestone record (Phase 13F-B, 2026-11).** Since this was written, [Phase 13F-E](phase-13f-e-agent-tasks.md) added task routes and a workbench. They use a task controller only when one is injected by a test; the launcher still constructs no runner, adapter or transport, so the statements below about reachability hold for an ordinary launch. Current state: [project status](../../overview/project-status.md).

**Status: offline foundation implemented and repository CI-verified
(`8092e01`, run 46208511690), tested against a deterministic Broker double.
Host isolation is not accepted, and production Agent Tasks are not enabled.
Production Broker is NO-GO.**

**Update (Phase 13F-C):** the offline mTLS transport
(`MutualTLSBrokerTransport`) and the production-authority wiring of the Core
Broker control app now exist; they are not wired to any route or UI. See
[Phase 13F-C](phase-13f-c-broker-transport.md).

Until host qualification authorizes dispatch, `DisabledBrokerTransport` refuses
every request before anything is sent; the 13F-C transport is exercised only in
offline tests. No route, Chat path, UI control or app factory
constructs the runner, the adapter or the production authority. Broker readiness,
Podman, host configuration and the client patch path are unchanged. The
integration-test token gate (`CoreBrokerAuthority.authorize_integration_task`)
refuses production tasks, and the production path never uses synthetic grants.

## Components

| Module | Responsibility |
| --- | --- |
| `synai/web/task_authority.py` — `ProductionTaskAuthority` | Durable SUPERVISED task records and plan approvals; the state machine; owner leases and fencing; the operation journal; the single execution slot; restart recovery and operator reconciliation. |
| `synai/web/broker_authority.py` — `CoreBrokerAuthority(production_authority=...)` | Existing signed claim/lease/result ledger. For `production_plan_approval` authorizations it calls `ProductionTaskAuthority.check_broker_operation` inside every claim issuance, live-claim validation, running mark and result record transaction. |
| `synai/web/broker_adapter.py` — `BrokerExecutionAdapter`, `BrokerToolAdapter` | Translates approved structured operations into versioned Broker requests. Classifies outcomes. Verifies reply identity, bounds and durable provenance and the result schema for each operation kind. Maps agent tools onto Broker operations. |
| `synai/web/task_lifecycle.py` — `ProductionTaskRunner` | Reuses the existing `ModelRouter`, `Planner`, `VerificationEngine`/`classify_failure`, `ReviewEngine` and `AgentPlan` to drive prepare → approval → execute → verify → repair → review → collect → cleanup. |
| `synai/coding_agent/planner.py` — `SnapshotPlanningWorkspace` | Planner repository/path validation answered only by `SnapshotWorker` queries against the bound immutable manifest. There are no Core `Path` reads. |
| `synai/web/database.py` schema v12 | `production_tasks`, `production_task_approvals`, `production_task_events`, `production_task_operations`, `production_execution_slot`. |

## Authorization record

A task is created by an authenticated web principal. It is bound to:
- a logical project, and that project's paired device and binding;
- an exact `ready` immutable snapshot and its manifest digest;
- `autonomy_mode = supervised`. `agent` and `autonomous` are refused: they are not plan approval;
- the policy fingerprint and version;
- a configured `ExecutionTarget`: target, approved image digest, image profile and resource profile.

Creation is idempotent per principal and key; a conflicting replay is refused.

`prepare` binds the context digest, the validated plan and plan digest, and the
route (selected models and provenance digest). It then requests approval for a
derived **scope**:
- operation kinds;
- mutable paths, the declared plan paths with per-path kinds: `create` only for
  paths absent from the manifest, `modify`/`delete` only for paths present in it;
- the manifest-derived verification checks (exact argv/cwd).

The approval stores an **authority digest** over principal, project, device,
binding, snapshot, manifest, context, plan, route, policy, target, image and
profiles, and scope. `_live_authority` recomputes that digest before every
consequential action: admission, every state advance, every journaled operation
and every Broker claim phase. A change to any covered field invalidates the
approval: `approval_authority_changed`, `approval_superseded`,
`approval_scope_tampered`, `task_route_changed`, `task_policy_changed`,
`task_target_changed`, revoked or expired binding, device or snapshot.

`decide_approval` has these properties:
- It is idempotent per decision key.
- It must come from the same principal digest.
- It must quote the expected plan digest.
- It is refused once expired.

`record_plan` supersedes any pending or approved approval.

**13F-E correction:** the authority digest now also includes the configured
image profile. An image-profile change invalidates approval; older records
lacking this field fail closed. Pending and approved work needs a new plan
approval; already admitted work needs conservative recovery.
See [13F-E](phase-13f-e-agent-tasks.md).

**Lifetimes:**
- Approval expiry bounds the decision-to-admission window.
- At admission, the Broker authorization and lease are fixed to
  `admission + execution_ttl_seconds`. The default is 1800 s budget plus 300 s
  cleanup grace. The runner budget must fit inside it, and two Broker
  operation timeouts (one in-flight operation plus `remove`) must fit inside
  the grace.
- After admission, live authority requires that the production authorization
  row is unrevoked and unexpired.

Revocation of the device, binding, snapshot or task closes all Broker authority:
claims, leases, grants and authorization. Cleanup after revocation is therefore
the Broker lease monitor's responsibility. That is a host acceptance gate and is
not proven here.

## State machine

```
created → snapshot_bound → context_ready → planned → awaiting_approval → approved
  → admitted → executing → verifying ⇄ repairing (≤2) → reviewing → collecting → cleanup
  → completed | failed | cancelled | timed_out
pre-admission: → failed | cancelled | timed_out | denied
execution: any → uncertain (slot held, Broker authority closed)
restart before any dispatch: admitted → interrupted
operator reconciliation only: uncertain → failed
```

- **Persistence and fencing.** Every transition is version-checked and recorded
  in `production_task_events`. Owner leases are monotonic generations:
  - a live lease is never taken over, even by the same owner identity;
  - an asyncio heartbeat renews the lease during long model calls;
  - a stale owner cannot act.
- **Operation journal.** Each Broker operation is journaled as
  `intent → claimed → dispatched → completed | failed | refused | uncertain`,
  bound to the owner generation. Only one unresolved operation per task is
  allowed.
- **Execution slot.** One global slot limits concurrency to one task. Only
  states that prove no Broker ownership remains release it, so `uncertain`
  holds it.
- **`finish()`.** Requires no unresolved operations, a completed `remove` if
  `prepare`/`start` completed, and a recorded result for `completed`.
- **`recover_after_restart()`.** Skips tasks whose owner lease is live. For the
  others:
  - `intent` → refused;
  - `claimed` → claim fenced as failed;
  - `dispatched` → uncertain;
  - pre-admission tasks are resumable;
  - an admitted task with no dispatch → interrupted (slot released);
  - otherwise → uncertain.

  Nothing is replayed.
- **`reconcile_uncertain()`.** Operator use. It resolves operations only from
  Broker results that Core recorded durably under the same completed claim with
  a valid digest. It releases the slot only when every operation is resolved and
  removal is proven. It never sends a Broker request.
- **`release_after_verified_removal()`.** Used only by the Phase 13F-D
  reconciliation service. It runs inside the same transaction that re-verifies
  stored Broker exact-allocation removal evidence and an explicit operator
  `release` decision, and it closes the authorization, contract and slot. See
  [Phase 13F-D](phase-13f-d-reconciliation.md).

## Broker adapter

**Claim flow.** Every operation follows these steps:
1. `begin_operation`: live authority, scope and state kinds, single in-flight, budget.
2. `issue_claim`: a short-lived Ed25519 claim bound to task, project, snapshot
   and digest, plan and digest, policy, approval, target, image and profiles,
   allocation, lease generation and fencing hash, operation id, kind and
   arguments digest. It is rechecked against the journal and live authority.
3. `dispatched` is recorded.
4. The request is submitted.
5. The reply is validated:
   - exact envelope keys;
   - canonical JSON within 2 MiB;
   - identity that matches the claim;
   - the durable `broker_task_results` row with the same claim, `completed`
     state and digest;
   - an identical result;
   - the per-kind schema (preimage/postimage digests, verify provenance,
     collect manifest digest, exact change-entry keys, unique paths).

**Outcome classification:**

| Event | Classification |
| --- | --- |
| Transport unavailable before send | `failed` (claim failed) |
| Rejected before running | `refused`/`failed` |
| Rejected after running | `uncertain` |
| Timeout | `uncertain` |
| Cancellation in flight | `uncertain` |
| Interrupted communication | `uncertain` |
| Integrity failure | `uncertain` |

Uncertain operations are never retried. Core never receives a runtime socket.
`command` is not a production kind. There is no shell-string or local fallback.

**Local-workspace assumptions, reconciled:**
- `Path` and workspace fingerprint are replaced by manifest-relative validated
  paths and the snapshot/manifest digest. Core never maps a Core path to a
  Broker path.
- Session and backend identity are replaced by the task, claim and allocation
  identity.
- Preimages and previews: the expected preimage is enforced by the Broker. The
  diff shows "preimage not captured" for a file that was never read.
- Verifier `terminal` operations are replaced by Broker `verify` with an
  approved argv.

## Supported and unsupported operations

| Agent/Broker operation | Production status |
| --- | --- |
| `list_files`, `read_file`, `write_file`, `patch_file`, `delete_file` | Supported through `BrokerToolAdapter`. Paths are validated as relative. Mutations are limited to the approved per-path kinds and carry the expected preimage digest, which is null for a create. |
| Repository search/symbols/context (`INTELLIGENCE_TOOLS`) | Supported only through `SnapshotWorker` queries on the bound snapshot. |
| `verify` | Only the approved manifest-derived checks: Python syntax, unittest discovery, pytest. No checks gives `verification_not_passed`, never success. |
| `prepare`, `start`, `status`, `complete`, `collect`, `cancel`, `terminate`, `remove` | Lifecycle kinds, each gated per state. |
| `terminal` | **Unsupported.** Model-generated commands are never executed. |
| `fetch_url` | **Unsupported.** Task containers have no egress. |
| Broker `command` | **Not representable** in production claims. |
| Client patch application | **Not implemented** in this milestone. Results set `client_workspace_modified: false`. |

## Verification

The deterministic `tests/broker_double.py` `FakeBroker` mirrors the order of
the checks in `BrokerService.dispatch`. `tests/test_production_tasks.py` drives
the real authority, claim ledger, adapter and runner through it.

- **Repository CI.** Commit `8092e0198ce570519060715eb64dd1ae2215c7df` passed
  [run 46208511690](https://github.com/bswiat1218/SynAI/actions/runs/46208511690):
  all three jobs succeeded.
- **Closeout review.** It added one runner budget check (C1).

This is protocol evidence only. **It is not production sandbox, isolation or
cleanup evidence.** Results, review findings and the closeout re-check are in
[Phase 13F-B verification](../../history/verification/phase-13-verification.md#phase-13f-b-production-task-authority--2026-11-28).

## First real disposable task prerequisites

| Area | State |
| --- | --- |
| Offline implementation | Completed. |
| Repository CI | Verified. |
| Real Broker transport | Offline implemented and tested (13F-C); no real-host handshake evidence. |
| Host isolation | Not accepted. |
| Production Agent Tasks | Not enabled. |

Production Broker remains **NO-GO**. Each step below needs its own explicit
authorization and evidence, in order.

| # | Prerequisite | Kind | Exit evidence |
| --- | --- | --- | --- |
| 1 | Read-only host inventory: kernel, identity, cgroup v2 delegation, LSM, Podman/crun versions, image digest, storage layout | **Host** (read-only, operator-approved) | Recorded facts; no host modification |
| 2 | Accepted Broker isolation and resource/storage boundaries: rootless containers, no egress, CPU/memory/pids limits, physical storage quota or dedicated volume, power-loss recovery | **Host** (explicit approval for any configuration change) | Independent review of real-runtime evidence; Broker readiness stays false until accepted |
| 3 | Production mTLS Broker transport replacing `DisabledBrokerTransport`, with pinned identities and the existing versioned protocol | **Offline code** first, then **host** acceptance | Offline portion done in [13F-C](phase-13f-c-broker-transport.md): real-HTTP mTLS tests against the Broker app with a deterministic execution double. Still required: real-host handshake evidence with operator-provisioned credentials, and tests against a real `BrokerService` on the accepted host |
| 4 | Verified allocation cleanup and reconciliation: Broker-side exact-allocation absence evidence; operator-authenticated reconciliation API; proven lease-monitor cleanup after revocation; resolves R2 | **Offline code** (protocol, API, tests), then **host** (real cleanup proof) | Offline portion done in [13F-D](phase-13f-d-reconciliation.md): uncertain tasks release the slot only on verified exact removal, with deterministic fake-runtime and loopback-mTLS tests. Still required: real Podman removal proof on the accepted host, and wiring the reconciliation service into the deployed Core |
| 5 | Task API/UI connection: authenticated, CSRF-protected create/approve/report routes and a separate Agent Task UI | **Offline code** | Web tests; execution control stays disabled while readiness is false; Chat stays tool-free |
| 6 | Live disposable end-to-end acceptance on the accepted host with a disposable project | **Host** (explicit approval) | Exact commit, image, host identity, configuration and evidence, plus independent review |

Steps 3–5 have offline portions that can proceed without host access. Steps
1, 2, 6 and the host portions of 3–4 require explicit operator approval of
the exact environment and operations. Client patch application remains a later
milestone.

# Project status

**Snapshot:** 2026-12-03, commit `d510af6d60b38007a6de219abb5c9cbe1847865b` on `main` (CI [run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411)). It includes the F1 worker-custody fix and the inventory script.

> **Superseded statement (2026-12-03, snapshot at `8aa8e1d`):** "A
> working-tree change set on top of it (the F1 worker-custody fix, the
> inventory script and this documentation) is not yet committed or run in
> CI." It was committed as `d510af6` and run in CI (run 47046935411).

This page is a navigational summary. It is **not** an acceptance authority.
The [A.5 acceptance matrix](../security/phase-13f-a5-acceptance.md), the
[verification record](../history/verification/phase-13-verification.md) and
the milestone records decide; if this page disagrees with them, they are
right. Status terms are defined in [terminology](terminology.md#status-vocabulary).

## In one paragraph

Browser Chat, project and device management, the Linux Client Agent and
immutable snapshots are implemented, tested and enabled by default. The whole
supervised Agent Task pipeline, from task creation through sandbox execution
to reconciliation, is implemented and tested offline, but it is switched off
by fixed refusals in code, not by configuration. No task has ever run in a
real sandbox. Nothing in this repository is host qualified or production
accepted.

## Current phase

| Item | State |
| --- | --- |
| Phase | 13, distributed web platform |
| Active milestone | [13F-E: Agent Task API and workbench](../milestones/phase-13/phase-13f-e-agent-tasks.md) |
| 13F-E offline acceptance | **Not accepted**; see the [classification below](#phase-13f-e-classification) |
| Production Broker and Agent Task execution | **NO-GO** |
| Working completion path | [Single-host path](../milestones/phase-13/single-host-phase-13.md): **adopted by the owner on 2026-12-03 as the product development target**. Its runtime design, [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md), is an owner-approved engineering direction, conditional on feasibility, its mandatory conditions, independent security review and host qualification; it is **not security-accepted and not production-authorized**. Engineering work: the [qualification plan](../milestones/phase-13/single-host-qualification.md). The [A.5 matrix](../security/phase-13f-a5-acceptance.md) remains in force for the existing Broker implementation |

## Available now

Enabled by default when `synai-web` or `synai-client` is started. Evidence is
offline and integration testing; there is no retained record of a deployed
instance, and no retained live-Ollama run.

| Capability | Status | Evidence |
| --- | --- | --- |
| Single-user login, sessions, CSRF | Implemented, offline verified, enabled | `synai/web/auth.py`; `tests/test_web_foundation.py` |
| Browser Chat: streaming, model selection, persistence, cancel, no tools | Implemented, integration verified, enabled | `synai/web/chat.py` (`tool_execution_enabled=False`); `tests/test_web_chat.py`; [13D acceptance results](../milestones/phase-13/phase-13d-web-chat.md#phase-13d-final-acceptance-results) |
| Web interface: Command Center, Chat, Projects, Workbench, Devices, Sandboxes, Settings | Implemented, offline verified, enabled | `web/src/`; frontend CI job |
| Logical projects, device pairing and authorization, workspace bindings | Implemented, offline verified, enabled | `synai/web/distributed.py`; `tests/test_web_distributed.py` |
| Client Agent: pair, authorize a directory, preview, consented snapshot upload | Implemented, offline verified, enabled | `synai/client/`; `tests/test_client_agent.py` |
| Immutable snapshot store with journaled commits and storage accounting | Implemented, offline verified, enabled | `synai/web/snapshots.py`; `tests/test_web_snapshot_journal.py` |

Limits that apply even to these: Linux only; one operator, no per-project
access control; one Core process per data root; snapshot exclusions are
heuristics and do not guarantee that no secret is uploaded; live Ollama
behaviour and manual screen-reader testing were not performed for 13D.

## Implemented but unavailable

Code and offline tests exist. The capability cannot be reached or refuses in
an ordinary launch.

| Capability | Why it is unavailable | Evidence class |
| --- | --- | --- |
| Agent Task create, prepare, approve, execute, cancel (API and workbench) | `production_task_controller()` returns `None`; every mutation returns `503 production_broker_not_qualified`; the UI disables the controls | Offline verified with an injected controller and a fake Broker only |
| Production task authority, claim ledger, Broker adapter, task runner ([13F-B](../milestones/phase-13/phase-13f-b-production-task-authority.md)) | A default launch constructs none of them. With `SYNAI_CORE_BROKER_CONTROL=1` Core constructs the claim authority and, given execution targets, the task authority and reconciliation service. The adapter, runner, controller and mTLS transport are never constructed | Offline verified against a deterministic Broker double |
| Core→Broker mTLS transport ([13F-C](../milestones/phase-13/phase-13f-c-broker-transport.md)) | `DisabledBrokerTransport` is used; nothing constructs the real transport | Offline verified: protocol integration over loopback mTLS with test PKI against a Broker execution double, not the real `BrokerService`; no real-host handshake |
| Operator reconciliation ([13F-D](../milestones/phase-13/phase-13f-d-reconciliation.md)) | Routes return `503 production_reconciliation_unavailable` unless Broker control and execution targets are configured. With them: read-only inspection and audit-only `retain` (in practice there is nothing to inspect or retain, because no production task can be created); every release is refused. Real mTLS reconciliation refuses with `broker_peer_pinning_unavailable` | Offline verified with a fake runtime |
| Sandbox Broker ([13F-A](../milestones/phase-13/phase-13f-a-sandbox-broker.md)) | `synai-broker` aborts at startup unless a provisioned, inspector-verified `broker_logs` storage role exists. No such provisioning has been carried out, so it cannot currently be started to serve its readiness route; if it did start, readiness would be false. Readiness is false on every startup path: `sqlite_file_quota_vfs_unaccepted` is recorded unconditionally, and `external_filesystem_resolution_unaccepted` and `runtime_storage_acceptance_pending` whenever verification runs to completion. Dispatch refuses `execution_unavailable`; the runtime adapter additionally refuses every Podman invocation and, as the innermost guard, `bind_source_resolution_unaccepted` | Offline verified with fake runtimes; no Podman process or container has been started |
| Protected registry owner IPC and crash-surviving supervisor | Marked not activated in source | Offline verified |
| Native quota inspector crates and SQLite directory-FD VFS (`prototypes/`) | Not wired into any service | Offline verified in the native CI job |
| Coding-agent backend (planner, verifier, repair, review, routing, policy) | Reachable only through the task runner above. The local `CodingAgentRuntime` engine has no entry point since the terminal interface was retired | Offline verified by unit tests |
| Supervised index/context worker | No HTTP route; used by the task runner | Offline verified |

## Not implemented

| Capability | State |
| --- | --- |
| Client-side patch application (referred to as Phase 13G) | Planned; no protocol, endpoint or client code |
| Identity-preserving runtime workspace adapter for the Broker | Planned; see the [workspace decision](../security/phase-13f-a5-workspace-architecture-decision.md), the [single-host path](../milestones/phase-13/single-host-phase-13.md#concrete-blocker) and the tmpfs design, [ADR 0008](../architecture/adr/0008-single-host-tmpfs-task-workspace.md) (conditionally owner-approved direction; not security-accepted). Implementation-ready design of record, not implemented: package 0 in the [qualification plan](../milestones/phase-13/single-host-qualification.md#package-0-tmpfs-workspace-runtime-adapter) |
| Stream-bound leaf pinning for mTLS reconciliation | Planned; implementation-ready design of record for [package A](../milestones/phase-13/single-host-qualification.md#package-a-stream-bound-mtls-identity), not implemented |
| Production Core or Broker image, service unit or deployment manifest | None exists |
| Multi-user access control, non-Linux clients, remote workers | Out of scope |

## Latest verification

| Evidence | Result |
| --- | --- |
| GitHub Actions [run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411) at `d510af6` (2026-12-03) | Observed from the job logs, not run locally: all four jobs succeeded. `tests`: 1,364 tests, OK, 31 skipped; `frontend`: vitest 68 passed, typecheck clean, vite build OK; `deterministic-native` and `toolcache-trust-diagnostic`: success. Includes the F1 worker-custody fix |
| Earlier: [run 47034633714](https://github.com/bswiat1218/SynAI/actions/runs/47034633714) at `8aa8e1d` (2026-12-03) | Observed through the Actions API, not run locally: all four jobs succeeded (`frontend`, `tests`, `deterministic-native`, `toolcache-trust-diagnostic`). The `tests` job ran 1,352 tests, OK, 31 skipped (25 Rust fixture-harness, 1 native golden-protocol, 1 unbuilt-VFS, 4 opt-in container or Ollama). The native job's log was not read beyond its success |
| F1 worker-custody fix, before commit (working tree on top of `8aa8e1d`) | Focused local fixture runs only: `RealWorkerTests` 8 OK; production-task, web production-task and index-worker modules 170 OK. Since committed in `d510af6` and run in CI (row above) |
| Earlier: [run 46603698148](https://github.com/bswiat1218/SynAI/actions/runs/46603698148) at `02c1ffa` (2026-12-01) | All four jobs succeeded; 1,347 tests, OK, 31 skipped |
| Earlier runs at `59f0c47` and `1fd830f` | Failed on seven test-fixture defects, corrected in `02c1ffa` |

This is offline evidence on a hosted runner. No `synai/` source changed
between `02c1ffa` and `8aa8e1d`; the commits in between touched only
documentation, development-agent configuration, scripts and tests. `d510af6`
adds the F1 fix in `synai/intelligence/worker.py`. See
[testing](../development/testing.md). Exact commands, earlier failures and
review findings are in the verification record entries for
[`d510af6`](../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03)
and
[`8aa8e1d`](../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03).

> **Superseded statement (2026-12-01):** "Changes made after `02c1ffa` have
> not been run in CI." Those commits were run in CI at `8aa8e1d` on
> 2026-12-03 (run above).

## Phase 13F-E classification

As of 2026-12-03, from the
[verification record](../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03):

| Level | Status |
| --- | --- |
| Implemented | Yes |
| Offline CI verified | Yes, at `d510af6` ([run 47046935411](https://github.com/bswiat1218/SynAI/actions/runs/47046935411)); earlier at `8aa8e1d` ([run 47034633714](https://github.com/bswiat1218/SynAI/actions/runs/47034633714)) |
| Independently security reviewed | No. Only bounded static reviews by agents of the same model family (reported as "Claude by Anthropic"; version not verifiable). Independent-model review was not established, so this gate is unresolved |
| Host qualified | No |
| Production accepted | No |

Phase 13F-E is **not offline accepted**; passing CI does not change that.
Production Broker and Agent Task execution remain **NO-GO**.

### Blockers by type

| Type | Open items |
| --- | --- |
| Code | Engineering packages A, 0, B, C and D in the [qualification plan](../milestones/phase-13/single-host-qualification.md#engineering-packages) (A and 0 have implementation-ready designs of record; none is implemented); the F1 Low residuals (innocent task terminally failed, no UI text); F2 `_recover` blocking wait |
| Review | A verifiably independent security review, including of the Package A and 0 designs; the independent export-parser review required by ADR 0008 |
| Host evidence | Campaign 1 awaits operator evidence (not reviewed; no host capability confirmed); campaigns 3–8 in the [qualification plan](../milestones/phase-13/single-host-qualification.md#qualification-campaigns); none executed |
| Operator decisions | Storage mechanism after campaign 1 review; D-2 (`noexec` on `/workspace`); removal of the bind-source refusal; the Package A decisions, including h11 as a direct dependency. Deferred by the owner: Podman runtime probes (`podman info`/`--version`), host modifications, LXD operations and unrelated repository maintenance (`LICENSE`/`NOTICE`, tracked `web/node_modules/`; see [known repository issues](#known-repository-issues)) |

**Next owner action:** supply the read-only inventory evidence for campaign 1,
as described in the
[qualification plan](../milestones/phase-13/single-host-qualification.md#campaign-1-status).

> **Superseded statements (2026-12-03, before the owner decision):** the
> operator-decision row began "Adopt or decline the single-host path and ADR
> 0008", and the next owner action was "review and decide on the proposed ADR
> 0008 and the single-host path, and run `scripts/single_host_inventory.sh`
> on the server with evidence retention". The decision is recorded in the
> [ADR 0008 decision record](../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03).

## Remaining qualification work

Product readiness and security acceptance are tracked separately. Passing
one does not satisfy the other.

### To accept 13F-E offline

Recorded in the [verification record](../history/verification/phase-13-verification.md) and [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md):

1. A fresh, verifiably independent security review. Reviews so far were
   static, ran no tests and could not establish model independence.
2. A decision on, or resolution of, the documented dependencies: protected
   anchoring of reconciliation history, independent physical supervision of
   workers across restart, exclusive Broker-instance ownership.
3. Stream-bound pre-dispatch leaf pinning before real mTLS reconciliation
   ([package A](../milestones/phase-13/single-host-qualification.md#package-a-stream-bound-mtls-identity)).
4. A full local discovery run needs an approved private scratch directory:
   the default `/tmp` fails the Broker fixtures' ancestry check.

### To run a first real task

In dependency order, from the [first-task prerequisites](../milestones/phase-13/phase-13f-b-production-task-authority.md#first-real-disposable-task-prerequisites) and the [single-host path](../milestones/phase-13/single-host-phase-13.md#dependency-ordered-implementation). Each host step needs its own explicit operator approval. The packages and campaigns for these steps are in the [single-host qualification plan](../milestones/phase-13/single-host-qualification.md).

1. Read-only host inventory (campaign 1): awaiting operator evidence; not
   reviewed; no host capability is confirmed.
2. A reviewed runtime workspace design and Broker isolation, storage and
   recovery evidence on a real runtime.
3. Real-host mTLS handshake evidence.
4. Real exact-allocation cleanup proof.
5. A disposable end-to-end task on the accepted host, independently reviewed.

### To accept the strict A.5 target

Every live column of the [A.5 matrix](../security/phase-13f-a5-acceptance.md#matrix) still requires real evidence or external approval. No row is production accepted. The record's [Campaign 1 incident section](../security/phase-13f-a5-acceptance.md#campaign-1-incident-progress-2026-10-17) names the first missing prerequisite: the operator-run, read-only P1A inventory and retained P1B output. The disposable-VM qualification package is not authorized.

P1A applies only to this strict A.5 LXD-removal campaign. It is not a prerequisite of the single-host path: the single-host read-only inventory (`scripts/single_host_inventory.sh`) leaves LXD untouched and only observes its presence (see the [qualification plan](../milestones/phase-13/single-host-qualification.md#read-only-host-inventory)).

## Critical blockers

| Blocker | Kind |
| --- | --- |
| No host-qualified sandbox: isolation, resource limits, storage bounds and cleanup are unproven on a real runtime | Host evidence and approval |
| Broker cannot hand a workspace to a container with accepted identity continuity | Engineering design |
| No independent security acceptance of any boundary | Review |
| No client patch application | Engineering, later milestone |
| No operator approval manifest for any VM, host or production operation | Owner authorization |

## Deployment limitations

- No production deployment artifact exists. The only container images in the
  repository are test fixtures.
- Core defaults to loopback HTTP. Remote use needs an operator-provided HTTPS
  reverse proxy.
- One Core process per data root; no multi-worker deployment.
- Installing `synai-broker` does not enable task execution, and it cannot currently be started without storage provisioning that has not been carried out.

See [deployment](../operations/deployment.md).

## Known repository issues

Reported, not changed by documentation work:

- `LICENSE` and `NOTICE` are referenced by `pyproject.toml` but were removed
  from the tree in commit `be083af`.
- `web/node_modules/` is tracked by Git (5,715 files) although `.gitignore`
  excludes it.
- `prompts/` and `results/` are not referenced by any source or test.

## Maintaining this page

Update it when a capability materially changes state, and only with evidence
you can link. Keep test output in the verification record and requirements in
their authoritative documents; link, do not copy. See
[contributing](../development/contributing.md#documentation-maintenance).

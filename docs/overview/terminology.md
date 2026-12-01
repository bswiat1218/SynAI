# Terminology

Terms and status labels used across SynAI documentation. Definitions follow
the source code and the [trust boundaries](../architecture/trust-boundaries.md);
where a record uses an older label, the mapping is given below.

## Components and surfaces

| Term | Meaning |
| --- | --- |
| **Core** | The FastAPI control-plane service started by `synai-web` (`synai/web/`). It owns browser authentication, Chat, project and device metadata, the immutable snapshot store and task authority. It has no container-runtime socket and no general host execution authority. |
| **Browser Chat** | The authenticated, streaming, tool-free conversation surface. It never executes tools, even when a model emits tool calls. |
| **Agent Task** | A supervised coding task bound to an immutable snapshot, a validated plan and an explicit approval. Separate from Chat. In source and API the current implementation is called a **production task** (`/api/v1/.../production-tasks`). |
| **Legacy task contract** | The older read-only, identity-only `distributed_tasks` records listed by `/api/v1/logical-projects/{id}/tasks`. Always reports `execution_available: false`. |
| **Client Agent** | The unprivileged Linux CLI `synai-client` (`synai/client/`). It pairs a device, authorizes a local directory and uploads consented, read-only snapshots. It has no shell, patch or write capability. |
| **Sandbox Broker** | The separate `synai-broker` service (`synai/broker/`) intended to run approved task operations in disposable rootless Podman containers under its own identity. Its readiness is false on every startup path, and it cannot currently be started without storage provisioning that has not been carried out. |
| **Coding-agent backend** | The library in `synai/coding_agent/` (planning, runtime, verification, repair, review, Git/checkpoints, policy, routing, memory) from Phases 0–12. |
| **Index/context worker** | The supervised, resource-bounded subprocess (`synai/intelligence/worker*.py`) that materializes, indexes and builds context from an immutable snapshot. |
| **Workbench** | The browser page for one logical project: Chat, snapshots, activity, memory status and bindings. The **Agent Tasks workbench** is the separate task page. |

## Identity and data

| Term | Meaning |
| --- | --- |
| **Logical project** | A Core-generated opaque project ID, independent of any filesystem path. |
| **Legacy project** | A Phase 13B operator-configured host-path registration (`SYNAI_WORKSPACES`). Read-only metadata; never aliased to a logical project. |
| **Device** | A paired Client Agent identity: an Ed25519 public key plus a device credential. Pending until an operator authorizes it. |
| **Workspace binding** | The association of one logical project with one authorized device. It carries no server-resolvable local path. |
| **Snapshot** | An immutable, bounded, digest-verified capture of source files for a project, device and binding. Not a live mount, not a patch. |
| **Execution target** | A configured tuple of target ID, approved image digest, image profile and resource profile. |
| **Claim** | A short-lived, Ed25519-signed, task-scoped authorization that Core issues for one Broker operation. |
| **Lease / fencing generation** | A monotonic ownership generation that prevents a stale owner or writer from acting. |
| **Allocation / slot** | Broker-side task storage and container ownership record; the **execution slot** in Core is the single global concurrency slot for production tasks. |
| **Project memory** | Opt-in Phase 12 SQLite memory bound to a local user, canonical path and filesystem identity. Not a logical-project identity. |
| **Data root** | Core's private application directory (`~/.synai`), owned by exactly one Core process through an exclusive lock. |

## Task and recovery vocabulary

| Term | Meaning |
| --- | --- |
| **Supervised** | The only autonomy mode accepted for production tasks: the exact plan must be explicitly approved. `agent` and `autonomous` exist in the local autonomy policy but are refused for production tasks. |
| **Uncertain** | Core cannot prove what the Broker did. The task keeps the execution slot and is never replayed. |
| **Reconciliation** | The operator path that can release an uncertain task, only on verified exact-allocation removal evidence. |
| **Custody** | Durable responsibility for a possibly live worker, container or cleanup; unresolved custody blocks release and reuse. |
| **Quarantine** | Retaining an ambiguous object or allocation, charged and untouched, pending operator review. |
| **NO-GO / GO** | The recorded decision on whether an environment or capability may be used. Production Broker and Agent Task execution are **NO-GO**. |
| **Fail closed** | On missing, stale or ambiguous authority the operation is refused; there is no fallback to host execution. |

## Status vocabulary

Use these terms when describing readiness. A subsystem can hold several at
once; never collapse them into a single percentage.

| Status | Meaning |
| --- | --- |
| **Planned** | A design exists; no implementation. |
| **Implemented** | Code exists; qualification is not established. |
| **Offline verified** | Supported by executed deterministic tests on fixtures, fakes or a developer or CI machine. |
| **Integration verified** | The relevant real components were tested together, for example the real FastAPI and React stack. A real transport in front of a test double is still offline verification. |
| **Host qualified** | Required evidence exists from the real target host, kernel and runtime. |
| **Production accepted** | Every applicable acceptance requirement is satisfied, including independent review. |
| **Operational** | Actually enabled and usable in a running deployment. |
| **Blocked** | A documented dependency or acceptance requirement prevents progress. |
| **Unknown** | No reliable evidence either way. |

Implemented does not imply operational. Offline verification is never
real-host or production acceptance.

### Labels found in older records

| Label in a record | Reads as |
| --- | --- |
| `COMPLETE_VERIFIED`, `OFFLINE_VERIFIED`, `PASS (unit)` | Offline verified, for the tested semantics only |
| `CI_VERIFIED` | Offline verified in GitHub Actions at the cited commit |
| `MODEL_ONLY` | Offline verified against a model or validator, not a real adapter |
| `IMPLEMENTED_UNTESTED`, `IMPLEMENTATION_MISSING` | Implemented without evidence; Planned |
| `SECURITY_REVIEW_REQUIRED` | Blocked on independent review |
| `LIVE_EVIDENCE_REQUIRED`, `INTEGRATION_PENDING` | Not host qualified |
| `EXTERNAL_APPROVAL_REQUIRED`, `PRIVILEGED_APPROVAL_REQUIRED` | Blocked on explicit operator approval |
| `not activated` | Implemented but not wired into the running service |
| `PARTIALLY COMPLETE — EXTERNAL ACCEPTANCE BLOCKED` | Offline work continues; acceptance needs external evidence or approval |

## Test and evidence classes

| Class | Meaning |
| --- | --- |
| **Class A** | Unprivileged deterministic tests in a normal developer workspace. |
| **Class B** | Disposable-VM qualification; requires an explicit operator approval manifest. |
| **Class C** | Production deployment; never implicitly permitted. |
| **A.5** | Phase 13F-A.5, the quota-aware task workspace and storage qualification target, tracked by the [13-row matrix](../security/phase-13f-a5-acceptance.md). |
| **Single-host target** | The narrower personal `home-server` completion path described in the [single-host path](../milestones/phase-13/single-host-phase-13.md). Recorded as a proposed target. It does not amend the A.5 matrix. |

# System overview

How SynAI 2.0 fits together **as implemented at the snapshot in
[project status](../overview/project-status.md)**. Each connection is marked
as enabled, implemented-but-refused, or planned. Normative rules are in
[trust boundaries](trust-boundaries.md); wire formats are in
[protocols](protocols.md). The original design baseline, with goals,
non-goals and the identity model in full, is [synai-2.0.md](synai-2.0.md).

## Components and trust domains

```mermaid
flowchart LR
    subgraph Browser["Operator's browser"]
        UI["React web interface"]
    end
    subgraph Client["Client machine, local user"]
        CA["Client Agent<br/>synai-client"]
        Project[("Project directory")]
    end
    subgraph CoreHost["Core host, Core identity"]
        Core["Core / FastAPI<br/>synai-web"]
        DB[("Metadata SQLite")]
        Snapshots[("Immutable snapshot store")]
        History[("Conversation history")]
        Worker["Index/context worker<br/>supervised subprocess"]
        Control["Broker control listener<br/>loopback mTLS, opt-in"]
    end
    Ollama["Ollama"]
    subgraph BrokerDomain["Broker identity, separate and unprivileged"]
        Broker["Sandbox Broker<br/>synai-broker"]
        Registry[("Broker registry")]
        Container["Rootless Podman<br/>task container"]
    end

    UI -->|"HTTP(S): session cookie + CSRF"| Core
    UI <-->|"WS(S): chat and activity events"| Core
    CA -->|"bounded reads after local authorization"| Project
    CA -->|"HTTP(S): signed device requests, snapshot chunks"| Core
    CA <-->|"outbound WS(S): presence, snapshot prompts"| Core
    Core --> DB
    Core --> Snapshots
    Core --> History
    Core -->|"HTTP: model list and chat stream"| Ollama
    Core -.->|"bounded IPC, task runner only"| Worker
    Core -.->|"mTLS: signed task operations"| Broker
    Broker -.->|"mTLS: claim validation, snapshot retrieval, results"| Control
    Broker -.-> Registry
    Broker -.->|"refused: readiness latched false"| Container
```

Solid lines are enabled in an ordinary launch; plain HTTP and WS are used
only on loopback, and anything else must be HTTPS and WSS. Dashed lines are
implemented and tested offline but are refused or never constructed by the
launchers.
Nothing connects a task result back to the client's project: patch
application is planned only.

| Component | Source | Trust domain | Wiring today |
| --- | --- | --- | --- |
| Web interface | `web/src/` | Browser | Served separately by Vite in development; talks only to Core's `/api/v1`. |
| Core | `synai/web/` | Core process account | Started by `synai-web`. One process per data root. |
| Client Agent | `synai/client/` | Local user on the client | Outbound connections only; opens no listener. |
| Index/context worker | `synai/intelligence/worker*.py` | Core account, resource-limited child | Called only by the task runner. An availability boundary, not a sandbox. |
| Broker control listener | `synai/web/broker_control.py` | Core account | Started only when `SYNAI_CORE_BROKER_CONTROL=1`. Loopback mTLS. |
| Sandbox Broker | `synai/broker/` | Separate Broker account | Aborts at startup without a provisioned, inspector-verified log storage role, which does not exist anywhere today. If started, readiness is false and execution is refused. |
| Coding-agent backend | `synai/coding_agent/` | Library inside Core | Reached only through the task runner, which is never constructed by a launcher. |
| Native prototypes | `prototypes/` | None | Not loaded by any service. |

## Core

Core is a single FastAPI application created by `synai.web.app.create_app`.
All public routes are under `/api/v1`, registered on one router.

| Area | What it does | Source |
| --- | --- | --- |
| Authentication | One Argon2id password; server-side sessions; exact-Origin and CSRF checks | `auth.py` |
| Chat | Conversations, turns, cancellation and a persisted event stream | `chat.py` |
| Projects and devices | Logical projects, pairing, device authorization, workspace bindings | `distributed.py`, `projects.py` |
| Snapshots | Signed chunked upload, validation, journaled commit, immutable store, expiry | `snapshots.py` |
| Activity | Durable per-project event cursors | `activity.py` |
| Agent Tasks | Production task routes, views and the reconciliation routes | `app.py`, `task_views.py`, `task_reconciliation.py` |
| Task authority | Supervised task records, approvals, owner leases, operation journal, single execution slot | `task_authority.py` |
| Claims | Ed25519-signed claims, leases, fencing and result ledger | `broker_authority.py` |
| Broker client | Operation adapter and mTLS transport | `broker_adapter.py`, `broker_transport.py` |
| Task runner | Prepare, approve, execute, verify, repair, review, collect, clean up | `task_lifecycle.py`, `task_controller.py` |

Core has no container-runtime socket, no Podman or Docker dependency, and no
route that reads project content from, or writes to, a client or host project
directory. The legacy Phase 13B registry opens operator-configured host paths
only to record their filesystem identity as read-only metadata.

What a launch constructs: a default `synai-web` constructs none of the task
authority, claim, Broker client or task runner components. With
`SYNAI_CORE_BROKER_CONTROL=1` it constructs the claim authority and, when
execution targets are configured, the production task authority and the
reconciliation service. The Broker adapter, task runner, task controller and
mTLS transport are never constructed outside tests.

## Chat and model use

```mermaid
sequenceDiagram
    participant B as Browser
    participant C as Core
    participant O as Ollama
    B->>C: POST /chat/sessions/{id}/turns (cookie, CSRF)
    C->>O: stream chat, no tool schemas
    O-->>C: content and reasoning deltas
    C-->>B: WSS events with durable cursor
    Note over C: Model tool calls are rejected, never executed
```

Chat uses the model the user selected, validated against the provider's model
list. It constructs `Agent` with `tool_execution_enabled=False`. The
deterministic `ModelRouter` (roles: planning, implementation, repair, review)
is used, within Core, only by the task runner and not by Chat. The local
`CodingAgentRuntime` library also uses it. The only model provider is
Ollama, reached over HTTP at `OLLAMA_URL`.

## Snapshot flow

```mermaid
sequenceDiagram
    participant U as Local user
    participant A as Client Agent
    participant C as Core
    participant B as Browser
    B->>C: request snapshot (optional prompt only)
    C-->>A: WSS snapshot request
    A->>A: bounded no-follow scan of the authorized directory
    A->>U: preview: paths, exclusions, sizes
    U->>A: types UPLOAD
    A->>C: signed begin, chunks, commit
    C->>C: verify sizes and SHA-256, build manifest, journal, seal
    C-->>B: snapshot metadata only
```

The browser can ask; only the local user can authorize a read and consent to
an upload. Core never sends source bytes to the browser. See the
[Client Agent guide](../milestones/phase-13/phase-13e-client-agent.md).

## Agent Task pipeline

Implemented and tested offline. In an ordinary launch a create request is
refused at the gate before any task record exists, so no later step is
reachable.

```mermaid
flowchart TD
    Create["Create request<br/>project, snapshot, target"] --> Gate{"Qualified controller?"}
    Gate -->|"no: ordinary launch"| Refuse["503 production_broker_not_qualified"]
    Gate -.->|"yes: tests only"| Prepare["Prepare<br/>verify snapshot, build context, route models, plan"]
    Prepare -.-> Approve["Explicit approval of the exact plan digest"]
    Approve -.-> Reserve["Reserve one execution key"]
    Reserve -.-> Execute["Execute steps as Broker operations<br/>one signed claim each"]
    Execute -.-> Verify["Verify approved checks"]
    Verify -.->|"fail, at most 2 repairs"| Execute
    Verify -.-> Review["Read-only review"]
    Review -.-> Collect["Collect bounded diff"]
    Collect -.-> Cleanup["Remove allocation"]
    Cleanup -.-> Done["completed"]
    Execute -.->|"outcome unknown"| Uncertain["uncertain<br/>slot held, never replayed"]
    Uncertain -.-> Reconcile["Operator reconciliation<br/>release only on verified exact removal"]
```

The gate is `production_task_controller()` in `synai/web/task_controller.py`,
which returns `None`. It is a fixed refusal, not a feature flag. Details:
[13F-B](../milestones/phase-13/phase-13f-b-production-task-authority.md),
[13F-D](../milestones/phase-13/phase-13f-d-reconciliation.md) and
[13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md).

Within the pipeline:

- Repository queries go only through the supervised worker against the bound
  snapshot. Core does not read project paths.
- Only `supervised` autonomy is accepted. Model-generated `terminal` commands
  and `fetch_url` are unsupported.
- Verification runs only checks derived from the snapshot manifest.
- Results set `client_workspace_modified: false`.

## Sandbox Broker

`synai-broker` is a separate process with its own identity and two HTTPS
routes for work: `POST /v1/tasks/{task_id}/operations` and
`POST /v1/tasks/{task_id}/reconciliation`, both requiring mutual TLS and a
Core-signed request. Before any side effect of an operation it calls back to
Core's control listener to validate live authority, and it retrieves the
exact authorized snapshot from there.

Its runtime adapter builds fixed rootless Podman arguments: non-root user
with a user namespace, all capabilities dropped, no-new-privileges, seccomp,
no network, read-only root with a 64 MiB `/tmp`, no log driver, CPU, memory
and PID limits, and a read-write bind of the Broker's own task workspace. No
Podman process has ever been spawned by it; tests use fake runtimes.

The refusals are layered:

- The process aborts at startup unless a provisioned, inspector-verified log
  storage role exists. None has been provisioned.
- Readiness is false on every startup path. `sqlite_file_quota_vfs_unaccepted`
  is recorded unconditionally; `external_filesystem_resolution_unaccepted`
  and `runtime_storage_acceptance_pending` whenever verification runs to
  completion.
- Dispatch refuses `execution_unavailable`.
- The runtime adapter refuses every Podman invocation, and as the innermost
  guard refuses container creation with `bind_source_resolution_unaccepted`,
  because no identity-preserving workspace handoff has been accepted.

See
[13F-A](../milestones/phase-13/phase-13f-a-sandbox-broker.md) and the
[A.5 matrix](../security/phase-13f-a5-acceptance.md).

## Persistence

| Store | Location | Contents |
| --- | --- | --- |
| Core metadata | SQLite under the data root, schema version 18, `PRAGMA user_version` migrations | Credentials, sessions, projects, devices, bindings, snapshot records and journal, chat index and events, activity, claims and leases, production tasks, approvals, events, operations, reconciliation |
| Snapshot store | `web-snapshots/` under the data root | Immutable, digest-verified source objects and manifests |
| Conversation history | Per-conversation JSON under the data root | Transcripts, written atomically |
| Project memory | `project-memory/memory.sqlite3` | Opt-in Phase 12 memory, bound to a local path identity |
| Checkpoints | `checkpoints/`, `checkpoint-snapshots/` | Local coding-agent checkpoints |
| Client Agent state | `~/.config/synai-client/` on the client | Device key, credential and local bindings, mode `0600` |
| Broker registry | SQLite in the Broker state directory | Tasks, operations, replay set, allocations, reconciliation requests |

The data root is `~/.synai` and is held by one Core process through an
exclusive lock. Do not delete conversations, memory databases or snapshot
data when changing an installation.

## Trust boundaries in brief

- Browser identity, device identity and Broker identity are separate
  namespaces with separate credentials. None substitutes for another.
- Local consent lives on the client. Core cannot grant it.
- Core authorizes; the Broker independently re-checks every claim against
  live Core authority and its own fixed policy.
- Uncertainty is durable and blocks reuse until an operator reconciles it.

The full matrix and threat assumptions are in
[trust boundaries](trust-boundaries.md).

## Where the detail lives

| Topic | Document |
| --- | --- |
| Goals, non-goals, identity namespaces | [Architecture baseline](synai-2.0.md) |
| Coding-agent internals | [Coding-agent backend](components/coding-agent-backend.md) |
| Worker limits and IPC | [Index/context worker](components/index-context-worker.md) |
| Wire formats | [Protocols](protocols.md) |
| Decisions and their rationale | ADRs in [`adr/`](adr/) |
| Environment variables | [Configuration](../operations/configuration.md) |

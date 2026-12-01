# SynAI 2.0 Trust Boundaries

This document records the mandatory architecture invariants and the current
resource-authority matrix. Invariants are normative; they do not imply that
Broker execution is accepted or enabled, or that a client-side patch workflow
exists. Implementation status is summarized in the
[system overview](./system-overview.md) and
[project status](../overview/project-status.md); the original baseline is
[synai-2.0.md](./synai-2.0.md).

## Mandatory invariants

1. SynAI Core is an orchestration control plane and must not possess general
   host execution authority.
2. Core does not receive unrestricted Docker/Podman sockets.
3. Core does not mount arbitrary host or client project directories.
4. Core stores only authorized application state and bounded snapshots.
5. Client Agents independently authorize local workspace reads and future
   modifications.
6. Browser authentication does not confer device-local authority.
7. Sandbox execution is restricted to disposable, task-scoped environments.
8. The Sandbox Broker may control only its own authorized task containers.
9. Task approvals, policy checks and execution-target restrictions remain
   independently enforced.
10. Project changes cannot be automatically applied to client devices.
11. Uncertain operations must not replay automatically.
12. Retired interfaces supply no execution fallback; compatibility data does
    not grant execution authority.

## Authority matrix

`—` means no authority; `metadata` means bounded authorized metadata only;
`conditional` means a narrowly authorized future capability, not ambient
authority. "Administer" is limited to the resource named in that column.

| Component | Read | Write | Execute | Authorize | Administer |
|---|---|---|---|---|---|
| Browser | Its authenticated Core views; chat transcript/activity and project/device/snapshot metadata. No snapshot source bytes or local files. | Chat prompts and allowed metadata actions through authenticated/CSRF-protected APIs. No project source writes. | Browser rendering only; no tool, shell, task or container execution. | Authenticates the operator to Core. An operator can explicitly authorize paired-device metadata and request a snapshot; this is not local consent or execution approval. | No Core host, client, Broker or runtime administration. |
| SynAI Core | Its authorized application state; validated immutable snapshots; configured legacy workspace identity/status metadata. | Private metadata, chat/history state, bounded upload staging and immutable snapshot objects. No arbitrary source-workspace mutation. | Own service logic and chat provider calls only; no distributed project code or general host commands. | Validates browser/device credentials and metadata actions. Cannot substitute for local consent or Broker policy/approval. | Its private metadata/snapshot storage and its own service lifecycle only; no client device or general container runtime administration. |
| Linux Client Agent | Locally registered directory only after local binding authorization; its protected local identity/config. Per-capture consent gates transmission, not preview reads. | Its own protected state and local receipts; future changes only after a separately reviewed local policy and explicit consent. Current version writes no project content. | Its own bounded scan, hashing and network client. No shell, build/test or project-code execution. | Local user authorizes the directory for scoped reads and separately approves each upload after preview. Browser/Core requests cannot create either authorization. | Its local credential/binding state only; cannot administer Core/Broker/runtime. |
| Sandbox Broker | Exact immutable task snapshot after authenticated task-claim validation. | Only its own disposable task container/layer and bounded result objects. No client workspace writes. | Only approved task workload in task-scoped containers subject to independent policy/limits. | Enforces Broker-side claim checks, fixed operation limits and cancellation, and re-checks each claim against Core's live claim authority over the Core control listener. That integration is implemented and verified offline only (Phases 13F-B and 13F-C); it is not host qualified. | Only task containers it created and verifies as its own. No Core/foreign runtime objects. |
| Task container | Its explicit task input and task-private filesystem. | Only task-private disposable writable storage. No host/client workspace. | Task code within Broker-imposed limits. | None. | None. |

Retired local execution backends have no authority in the distributed design.

## Data and identity boundaries

- Browser session tokens and CSRF secrets are distinct from device
  credentials and Ed25519 private keys.
- A logical project ID does not identify a filesystem path.
- A binding joins a logical project, paired device and local Client Agent
  association; it does not contain a server-resolvable local path.
- Snapshot identity binds a project, source device, binding, canonical
  manifest and content digests. Its files are untrusted source input.
- The [index/context worker](components/index-context-worker.md) is a
  fixed supervised Core subprocess for untrusted snapshot materialization,
  verification, parsing and context generation. Kernel resource/process
  limits and exact pidfd termination do not grant Broker authority or prove
  hostile same-UID filesystem isolation. Browser task routes exist since
  Phase 13F-E but refuse every mutation with ordinary initialization.
- Legacy path-based project identity and Phase 12 memory namespace are not
  distributed logical-project identities.
- Broker allocation IDs and task claim IDs are not container IDs or
  independent proof of runtime ownership.
- Capabilities are descriptive inputs only. A feature string never grants
  authorization or proves that a device/target enforces the advertised
  behavior.

## Threat assumptions

- Network links may be observed, interrupted, replayed or redirected. Remote
  Client Agent transport requires HTTPS/WSS with normal TLS certificate
  validation. Device request authentication additionally binds body/path,
  timestamp and one-time nonce.
- Browser sessions may be stolen or abused; CSRF, Origin validation,
  HttpOnly/SameSite cookies, rate limits, expiry and revocation reduce but do
  not eliminate this risk.
- A paired device may be compromised. Revocation and binding checks limit
  access, but the client runs with the local user's filesystem permissions.
- Project source and model-facing source are untrusted and may contain
  malicious instructions, vulnerable code or secrets.
- A single-user Core deployment trusts its operator and process account.
  Compromise of that account/process compromises its authorized metadata and
  retained snapshots.
- A future Broker host/kernel/runtime compromise defeats container-level
  assumptions. Rootless Podman reduces authority; it is not a kernel
  isolation proof.
- Local file reads can race with other processes; no-follow/identity/digest
  checks and retries detect many changes but do not make the filesystem
  globally immutable.
- Storage protection assumes private ownership/modes and operating-system
  access controls. Disk theft, privileged host access and backups require
  separate protections.
- A single data-root owner process is assumed. Only the web service can
  acquire the lock; old owner labels remain readable for conflict reporting.

## Known limitations

- Client path exclusions and preview are conservative heuristics, not
  complete secret detection or redaction.
- Browser authentication is single-user, not project-level multi-tenant ACL.
- Server-side WebSocket device responses rely on TLS and ordered framing;
  they are not separately signed by a Core signing key.
- The legacy `distributed_tasks` table and identity contract do not establish
  a durable claim/fencing authority. The Phase 13F-B production task authority
  and claim ledger do, but only as offline-verified code. A default launch
  does not construct them; the opt-in Broker control listener constructs the
  claim ledger and, given execution targets, the task authority, while the
  task runner and Broker transport are never constructed outside tests.
- The Broker has a restricted service/runtime implementation, but production
  service identity, deployment evidence and security acceptance are missing.
- Standalone local `Sandbox` code can use a configured runtime and image,
  bridge networking and a read-write workspace mount. It is not used by Core
  web dispatch and is not a Broker guarantee; direct host execution was
  removed.
- The existing architecture does not guarantee atomic multi-file restoration
  or mutation; it reports per-file state and does not replay uncertain work.
- There is no distributed patch format, client-side application protocol or
  receipt implementation.

## Enforcement allocation

| Invariant | Primary enforcement point | Independent verification required |
|---|---|---|
| Core lacks host execution/runtime authority | Core package/deployment dependencies and mounts; no runtime socket/API | Inspect production process UID, mounts, sockets, capabilities and outbound ACLs. |
| No arbitrary project mount | Broker request schema and fixed mount policy; Core only stores snapshots | Broker-side path/mount rejection and runtime inspect tests. |
| Local read/write consent | Client registry, preview, explicit capture consent; future patch consent | Client tests for binding revocation, noninteractive denial, path races and consent replay. |
| Browser/device separation | Separate auth dependencies and credentials | Cross-namespace negative tests for every route/socket. |
| Task/approval/policy boundary | `ProductionTaskAuthority` (SUPERVISED plan approval bound by an authority digest to principal, project, device, binding, snapshot, manifest, plan, route, policy, target, image and profiles, and scope), rechecked inside every `CoreBrokerAuthority` claim phase; see [Phase 13F-B](../milestones/phase-13/phase-13f-b-production-task-authority.md). Production transport is disabled. | Broker repeats all checks; tampered/stale authorization tests (offline fake-Broker evidence only); real Broker host acceptance outstanding. |
| Task-scoped disposable execution | Broker container construction with a fixed profile (`synai/broker/runtime.py`); verified only with fake runtimes, and container start is currently refused | Inspect namespaces, mounts, capabilities, network and resource quotas on real rootless runtime. |
| Ownership | Broker-created owner labels and registry ledger plus runtime verification; implemented, verified only with fake runtimes | Reject foreign/replaced containers before every control action. |
| No replay | Durable claim ledger plus production operation journal (`intent → claimed → dispatched → …`); uncertain operations are never retried, and reconciliation uses only durable Core-recorded results | Crash injection around every side effect and lost acknowledgment, on the real Broker host. |
| No automatic patch application | No current path; future Client Agent must implement explicit gate | Negative tests proving browser/task completion cannot cause local writes. |

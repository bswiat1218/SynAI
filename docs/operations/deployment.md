# Deployment and running services

What can be run today, in what topology, and where recovery procedures are
documented. Settings are in the [configuration reference](configuration.md).

## Read this first

- **There is no production deployment.** The repository contains no Core or
  Broker production image, service unit or deployment manifest. The only
  container images are test fixtures.
- **Nothing here is production accepted.** See
  [project status](../overview/project-status.md).
- **Agent Task execution cannot be enabled by deployment.** It is refused in
  code until a host is qualified and the refusal is deliberately removed
  under review.
- **Host changes need explicit approval.** Creating accounts, changing
  storage or quotas, installing services, pulling or loading images and
  running containers each require the operator's approval of the exact
  environment and operation. Documentation, tests and agent modes are not
  that approval.

## What you can run

| Service | Command | Purpose today |
| --- | --- | --- |
| Core | `synai-web` | Browser login, Chat, projects, devices, snapshots |
| Web interface | Vite (`npm run dev`, or a built bundle behind your own web server) | The user interface |
| Client Agent | `synai-client` | Pair a Linux machine and upload consented snapshots |
| Sandbox Broker | `synai-broker` | Nothing: it aborts at startup without provisioned storage (see below) |

Setup steps are in [getting started](../development/getting-started.md) and
the [Client Agent guide](../milestones/phase-13/phase-13e-client-agent.md).

## Supported topology

- **One operator.** Authentication is a single password. There is no
  per-project access control.
- **One Core process per data root.** Core takes an exclusive lock on
  `~/.synai`. Multiple workers or processes on the same root are not
  supported; do not bypass the lock.
- **Loopback by default.** Core listens on `127.0.0.1:8765` over HTTP.
- **Core does not serve the web interface.** Serve the built frontend
  yourself and route `/api` to Core.

### Remote browser or client access

Put an authenticated HTTPS reverse proxy in front of Core, keep Core bound to
loopback or a private network, firewall the application port, and set
`SYNAI_PUBLIC_ORIGIN` to the exact external HTTPS origin. Core does not
enable CORS and does not trust forwarded-origin headers. The Client Agent
accepts plain HTTP only for loopback; any other Core must be HTTPS with a
normally validated certificate. Details:
[Phase 13B](../milestones/phase-13/phase-13b-web.md#service-configuration-and-deployment).

### Core must not be given

- a Docker or Podman socket, or runtime credentials;
- mounts of client or arbitrary host project directories.

These are architecture invariants, not preferences; see
[trust boundaries](../architecture/trust-boundaries.md).

## Data and backups

Core keeps its metadata database, snapshot store, conversation history and
any project memory under the data root. The Client Agent keeps its device
key and credential in `~/.config/synai-client/`, which contains an
unencrypted private key under mode `0600`.

- Do not delete conversations, memory databases or snapshot data when
  changing an installation.
- Stop the previous Core version before starting a newer one against the
  same data root. Startup migrates the metadata schema to the current
  version, and older code does not implement newer protocols; see the
  migration note in
  [13F-E](../milestones/phase-13/phase-13f-e-agent-tasks.md#workbench-and-limitations).
- Core's storage limits are application admission limits, not a
  filesystem-enforced bound. Crash recovery has not been validated against
  power loss.

## Sandbox Broker

`synai-broker` cannot currently be started. Its startup first verifies a
provisioned, inspector-verified `broker_logs` storage role and exits if that
fails; no such storage or inspector service has been provisioned. If it were
started, its readiness report would be false and no configuration changes
that. This follows from the source (`synai/broker/cli.py`,
`synai/broker/app.py`); it was not executed for this document. The operator
provisioning procedure exists as an **unexecuted** proposal in
[13F-A](../milestones/phase-13/phase-13f-a-sandbox-broker.md#operator-provisioning-procedure-not-executed)
and the [A.2 package](../security/phase-13f-a2-qualification.md#operator-provisioning-and-rollback-procedure).
Do not follow either on a real host without the approvals they describe.

The read-only host observations an operator may collect first are listed in
the [single-host path](../milestones/phase-13/single-host-phase-13.md#operator-actions-and-authorization-order).

## Recovery and troubleshooting pointers

| Situation | Where it is documented |
| --- | --- |
| Client Agent pairing, connection or upload problems | [Client Agent guide: troubleshooting](../milestones/phase-13/phase-13e-client-agent.md#troubleshooting-and-compatibility) |
| Interrupted snapshot commit, quarantined staging, storage admission refused | [Single-host path: what exists](../milestones/phase-13/single-host-phase-13.md#what-exists) and the [verification record](../history/verification/phase-13-verification.md#crash-safe-snapshot-commits-and-storage-accounting--2026-11-28) |
| Index/context worker failures and unresolved ownership | [Index/context worker: ownership, termination and recovery](../architecture/components/index-context-worker.md#ownership-termination-and-recovery) |
| A production task stuck in `uncertain` | [13F-D operator workflow](../milestones/phase-13/phase-13f-d-reconciliation.md#operator-workflow) |
| Ambiguous task creation or stale CSRF token in the workbench | [13F-E: workbench and limitations](../milestones/phase-13/phase-13f-e-agent-tasks.md#workbench-and-limitations) |
| Broker registry loss or untrusted registry | [13F-A: registry trust and operator recovery](../milestones/phase-13/phase-13f-a-sandbox-broker.md#high-3-registry-trust-and-operator-recovery) |
| Interrupted Chat turn | Marked interrupted on restart and never replayed; see [13D](../milestones/phase-13/phase-13d-web-chat.md#browser-chat) |

In every case the rule is the same: an uncertain operation is not retried
automatically, and ambiguous data is kept, not deleted.

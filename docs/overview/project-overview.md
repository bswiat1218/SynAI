# Project overview

SynAI 2.0 is a self-hosted, web-first AI coding platform for a single operator.
It pairs locally run [Ollama](https://ollama.com) models with a browser
interface, and is designed so that AI-directed work on a project can only ever
happen inside an isolated, task-scoped sandbox that the control plane does not
administer.

For what is usable today, read [project status](project-status.md). This page
describes purpose and shape, not readiness.

## What it is for

- **Chat** with local models from a browser, with persisted conversations.
- **Capture** a project from a Linux machine as an explicitly consented,
  immutable snapshot.
- **Run supervised Agent Tasks** against such a snapshot: plan, obtain explicit
  approval, execute in an isolated sandbox, verify, repair within bounds,
  review, and return a bounded, provenance-bound diff.
- **Apply** an approved result back to the original project only through a
  separate, locally confirmed step on the client.

The first two exist. The third is implemented behind fixed refusals and has
never run on a real sandbox. The fourth is not designed in detail or
implemented. See [project status](project-status.md) and the
[roadmap](roadmap.md).

## Components

| Component | Entry point | Role |
| --- | --- | --- |
| Core | `synai-web` | FastAPI control plane: authentication, Chat, projects, devices, snapshots and task authority. |
| Web interface | `web/` | React and TypeScript single-page application, Slate Dark only. |
| Client Agent | `synai-client` | Linux CLI that pairs a device and uploads locally consented snapshots. |
| Sandbox Broker | `synai-broker` | Separate service meant to run task operations in rootless Podman containers. |
| Coding-agent backend | library | Planning, verification, repair, review, policy, routing and memory. |
| Native prototypes | `prototypes/` | Experimental Rust quota-inspector crates and a C SQLite VFS. Not wired into any service. |

The [system overview](../architecture/system-overview.md) shows how they
connect.

## Design principles

These are binding and are stated in full in the
[trust boundaries](../architecture/trust-boundaries.md).

- Core is a control plane. It never receives a container-runtime socket,
  arbitrary host execution or the ability to change a client's project files.
- Chat and Agent Tasks are different products. Chat never executes tools.
- A browser login never grants access to a device's files. The local user
  authorizes a directory and consents to each upload.
- Work happens on immutable snapshots, not live checkouts.
- Approvals are explicit and scoped. Uncertain operations are never replayed.
- When authority is missing or ambiguous, the system refuses.

## Scope

In scope today: one operator, one host, Linux, Python 3.12.x, local Ollama
models.

Out of scope: multi-user or multi-tenant access control, horizontal scaling,
non-Linux clients, remote execution workers, GPU targets and network-enabled
task workloads. The retired terminal interface and bundled editor are not
coming back; see [Phase 13F-0](../milestones/phase-13/phase-13f-0-cleanup.md).

## Licensing

`pyproject.toml` declares Apache-2.0 and names `LICENSE` and `NOTICE`. Those
two files are not present in the repository at the time of writing. Restoring
them is an owner decision; see [project status](project-status.md#known-repository-issues).

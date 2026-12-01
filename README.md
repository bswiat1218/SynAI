# SynAI — Self-Hosted Distributed AI Coding Platform

SynAI 2.0 is a web-first Ollama coding platform: a FastAPI control plane
(Core), a React/TypeScript Slate Dark interface, a Linux Client Agent and a
separately isolated Sandbox Broker.

**Documentation starts at [docs/index.md](docs/index.md).**

## Current capabilities

Available when the services are started:

- Browser Chat with authenticated streaming and conversation persistence.
  Chat never executes tools.
- Command Center, Workbench, projects, device pairing and immutable snapshots.
- `synai-client`: locally authorized Linux workspace snapshots with
  per-upload consent.

Implemented and tested offline, but **not available**:

- The supervised Agent Task workbench, task authority, Core–Broker transport
  and reconciliation. Every task mutation is refused in an ordinary launch.
- `synai-broker`: an isolated execution service. It cannot currently be
  started without storage provisioning that has not been carried out, and
  its readiness is refused pending runtime security acceptance.

**Real Agent Task execution and client-side patch application remain
unavailable.** They are not enabled by installing or starting the Broker, or
by any configuration.

The authoritative summary, with evidence and blockers, is
[project status](docs/overview/project-status.md). Milestones are in the
[roadmap](docs/overview/roadmap.md).

## Quick start

SynAI supports **Python 3.12.x only** (`>=3.12,<3.13`).

```sh
python3.12 -m venv .venv-3.12
.venv-3.12/bin/python -m pip install -e .
cd web && npm ci
```

Supported entry points are `synai-web`, `synai-client` and `synai-broker`.
Interpreter requirements (SQLite extension loading), first-run settings and
frontend scripts are in [getting started](docs/development/getting-started.md).
Settings are in the [configuration reference](docs/operations/configuration.md).

## Architecture and safety

Core is the control plane and has no arbitrary host execution or general
filesystem mutation authority. The Client Agent enforces local workspace
authorization and per-capture upload consent. Broker execution may occur only
inside approved, task-scoped containers under a separate service identity. Do
not expose a container runtime socket to Core.

Read the [system overview](docs/architecture/system-overview.md),
[trust boundaries](docs/architecture/trust-boundaries.md),
[protocols](docs/architecture/protocols.md), the
[Client Agent guide](docs/milestones/phase-13/phase-13e-client-agent.md) and
the [security records](docs/security/README.md).

## Tests

```sh
.venv-3.12/bin/python -m unittest discover -s tests
cd web && npm run typecheck && npm test && npm run build
```

Opt-in gates, CI jobs, browser acceptance and environment constraints are in
[testing](docs/development/testing.md).

## Data

Do not delete private conversations, memory databases or snapshot data when
changing installations.

## License

`pyproject.toml` declares Apache-2.0 and references `LICENSE` and `NOTICE`.
Those files are currently absent from the repository; see
[known repository issues](docs/overview/project-status.md#known-repository-issues).

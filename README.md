# SynAI — Self-Hosted Distributed AI Coding Platform

SynAI 2.0 is a web-first Ollama coding platform with FastAPI, a React/TypeScript Slate Dark interface, a Linux Client Agent and a restricted Sandbox Broker.

## Current capabilities

- Browser Chat with authenticated streaming, conversation persistence and no tool execution.
- Command Center, Workbench, projects, device status and immutable snapshots.
- Agent Task workbench and authenticated control-plane contracts, verified offline only.
- `synai-client`: locally authorized Linux workspace snapshots with per-upload consent.
- Offline supervised snapshot indexing/context with hard subprocess resource
  limits; see [worker architecture](docs/development/index-context-worker.md).
- `synai-broker`: isolated execution service, subject to Phase 13F-A runtime security acceptance.

**Real Agent Task execution and client-side patch application remain unavailable.**
They are not enabled by installing the Broker.

For the personal `home-server` scope, proposed completion path and current
execution blockers, see the [single-host reassessment](docs/development/single-host-phase-13.md).

## Installation and development

SynAI supports **Python 3.12.x only** (`>=3.12,<3.13`), including current
maintenance and security patch releases. Python 3.13 and newer require a
deliberate migration. `.python-version` selects the supported minor version.

Install an extension-capable Python 3.12 interpreter, then create a new
environment from the checkout:

```sh
python3.12 --version
python3.12 -m venv .venv-3.12
.venv-3.12/bin/python -m pip install -e .
.venv-3.12/bin/python -m pip check
.venv-3.12/bin/python - <<'PY'
import _sqlite3
import sqlite3
import sys

print(f"Python: {sys.version}")
print(f"Executable: {sys.executable}")
print(f"SQLite: {sqlite3.sqlite_version}")
print(f"SQLite module: {getattr(_sqlite3, '__file__', 'built-in')}")
if sys.version_info[:2] != (3, 12):
    raise SystemExit("SynAI requires Python 3.12.x")
if sys.flags.optimize:
    raise SystemExit("Native tests must run without Python optimization")
if not all(hasattr(sqlite3.Connection, name) for name in
           ("enable_load_extension", "load_extension")):
    raise SystemExit("This Python build lacks SQLite extension loading")
if not getattr(_sqlite3, "__file__", None):
    raise SystemExit("Protected-owner tests require a dynamically loaded _sqlite3")
connection = sqlite3.connect(":memory:")
try:
    connection.enable_load_extension(True)
    connection.enable_load_extension(False)
finally:
    connection.close()
print("SQLite extension loading: available")
PY
```

Use a different new path if `.venv-3.12` already exists; do not silently
replace an existing environment. Some Python builds omit SQLite extension
loading even when SQLite itself works. Use a build configured with
`--enable-loadable-sqlite-extensions` for the native tests; do not skip those
tests to compensate for an interpreter-build deficiency. Native builds also
require a C compiler and SQLite development headers.

The deterministic native CI job pins SQLite 3.45.1. SQLite 3.46.1 also passes
the local native checks, but the prototype VFS currently fails WAL tests with
SQLite 3.54.1 even when extension loading is enabled. Qualify a newer SQLite
engine separately rather than weakening those tests. Broker tests also require
Linux memfd sealing and `posix_spawn` session support; run the suite rather
than assuming every Python 3.12 build provides those capabilities.

Supported entry points are `synai-web`, `synai-client`, and `synai-broker`.
For the frontend, use `cd web && npm ci`, then follow `web/package.json`
scripts. Configure credentials and data roots before starting services; see
the dedicated phase guides.

### Future Python upgrades

To adopt Python 3.13 or newer, deliberately update the version range and
classifier in `pyproject.toml`, `.python-version`, Pipenv and native interpreter
selectors, Python-based CI and container images, and fixture version checks.
Provision and verify extension-capable interpreters and the pinned SQLite
engine, install into a clean environment, and pass the full Python and
deterministic-native acceptance suites without weakening security checks.
Record the results and update this policy before declaring the new version
supported.

## Architecture and safety

Core is the control plane and has no arbitrary host execution or general filesystem mutation authority. The Client Agent enforces local workspace authorization and per-capture upload consent. Broker execution occurs only inside approved, task-scoped containers under a separate service identity. Do not expose a container runtime socket to Core.

Read [architecture](docs/architecture/synai-2.0.md), [trust boundaries](docs/architecture/trust-boundaries.md), [protocols](docs/architecture/protocols.md), [Client Agent guide](docs/phase-13e-client-agent.md), and [Broker guide](docs/phase-13f-a-sandbox-broker.md).

## Tests

`python -m unittest discover -s tests`; frontend scripts live in `web/package.json`. Browser integration instructions are in `docs/phase-13d-web-chat.md`.

Do not delete private conversations, memory databases or snapshot data when changing installations. Apache-2.0; see LICENSE and NOTICE.

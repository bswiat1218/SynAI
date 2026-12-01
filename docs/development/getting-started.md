# Getting started

How to set up a SynAI development checkout. For what the services can do once
running, see [project status](../overview/project-status.md); for settings,
see [configuration](../operations/configuration.md).

## Requirements

- Linux.
- **Python 3.12.x only** (`>=3.12,<3.13`). `.python-version` selects the
  supported minor version. Python 3.13 and newer require a deliberate
  migration; see [Future Python upgrades](#future-python-upgrades).
- A Python build with SQLite extension loading
  (`--enable-loadable-sqlite-extensions`) and a dynamically loaded `_sqlite3`,
  for the native and protected-owner tests.
- Node.js for the frontend. CI uses 22.22.1.
- For native prototype work only: a C compiler, SQLite development headers
  and a Rust toolchain. CI pins Rust 1.99.0 and SQLite 3.45.1.
- An Ollama endpoint for real model use. It is not needed to start Core or to
  run the tests.

## Python environment

Create a new environment from the checkout and verify the interpreter:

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
loading even when SQLite itself works. Do not skip the native tests to
compensate for an interpreter-build deficiency.

SQLite 3.46.1 also passes the local native checks. The prototype VFS currently
fails WAL tests with SQLite 3.54.1 even when extension loading is enabled.
Qualify a newer SQLite engine separately rather than weakening those tests.
Broker tests also require Linux memfd sealing and `posix_spawn` session
support; run the suite rather than assuming every Python 3.12 build provides
them.

## Entry points

`pip install -e .` provides three console scripts:

| Script | Service |
| --- | --- |
| `synai-web` | Core |
| `synai-client` | Client Agent |
| `synai-broker` | Sandbox Broker |

## Run Core and the web interface locally

Core serves only the API. The web interface is a separate Vite application.

```sh
# Terminal 1: Core on http://127.0.0.1:8765
SYNAI_INITIAL_PASSWORD='choose-at-least-12-bytes' \
SYNAI_PUBLIC_ORIGIN='http://127.0.0.1:5173' \
.venv-3.12/bin/synai-web

# Terminal 2: frontend
cd web
npm ci
npm run dev
```

- `SYNAI_INITIAL_PASSWORD` is needed only until a credential exists. Remove
  it afterwards. Do not put it in source control or shell history you share.
- `SYNAI_PUBLIC_ORIGIN` must be the exact origin the browser uses, because
  state-changing requests are checked against it. With the Vite development
  server that is the Vite origin, as the integration harness in
  `web/e2e-support/integration_server.py` does for its own port.
- Vite forwards `/api` to `http://127.0.0.1:8765` unless `SYNAI_API_TARGET`
  is set.
- Core stores its data under `~/.synai` and holds an exclusive lock on it.

Agent Task execution stays unavailable however Core is started.
`synai-broker` does not change that, and cannot currently be started without
storage provisioning; see [deployment](../operations/deployment.md#sandbox-broker).

To use the Client Agent against this Core, follow the
[Client Agent guide](../milestones/phase-13/phase-13e-client-agent.md).

## Frontend scripts

Run from `web/`:

| Script | Purpose |
| --- | --- |
| `npm run dev` | Vite development server |
| `npm run typecheck` | TypeScript project check |
| `npm test` | Vitest unit tests |
| `npm run build` | Typecheck and production build |
| `npm run test:e2e` | Playwright with mocked API and WebSocket |
| `npm run test:e2e:integration` | Playwright against the real FastAPI and React stack with a deterministic provider |
| `npm run api:types` | Regenerate `web/openapi.json` and `src/api/schema.d.ts`. The script calls `./.venv/bin/python`; adjust the interpreter path if your environment differs |

## Native prototypes

The Rust quota-inspector crates and the C SQLite VFS under `prototypes/` are
separate projects with their own manifests. There is no workspace-level
Cargo manifest. Read the relevant README and `Makefile` or `Cargo.toml`
before building:

- [`quota-inspector`](../../prototypes/quota-inspector/README.md)
- [`quota-inspector-abi`](../../prototypes/quota-inspector-abi/README.md)
- [`quota-inspector-native`](../../prototypes/quota-inspector-native/README.md)
- [`quota-inspector-protocol`](../../prototypes/quota-inspector-protocol/README.md)
- [`sqlite-dirfd-vfs`](../../prototypes/sqlite-dirfd-vfs/README.md)

None of them is loaded by a SynAI service.

## Future Python upgrades

To adopt Python 3.13 or newer, deliberately update the version range and
classifier in `pyproject.toml`, `.python-version`, Pipenv and native
interpreter selectors, Python-based CI and container images, and fixture
version checks. Provision and verify extension-capable interpreters and the
pinned SQLite engine, install into a clean environment, and pass the full
Python and deterministic-native suites without weakening security checks.
Record the results and update this policy before declaring the new version
supported.

## Next

- [Testing](testing.md)
- [Contributing and documentation maintenance](contributing.md)
- [System overview](../architecture/system-overview.md)

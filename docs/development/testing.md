# Testing

Test commands, opt-in gates, CI jobs and the environment constraints that
affect them. Record what you actually ran and its outcome in the
[verification record](../history/verification/phase-13-verification.md); a
test file existing is not a result.

## Evidence classes

Passing tests here are **offline verification**. They never establish
real-host, runtime or production acceptance. Fixture, fake-runtime and
Broker-double results must not be reported as live-kernel or container
evidence. See [terminology](../overview/terminology.md#status-vocabulary).

## Python

The suite uses `unittest`. Use a verified Python 3.12 environment (see
[getting started](getting-started.md)).

```sh
# Focused, preferred first
PYTHONPATH=tests .venv-3.12/bin/python -m unittest tests.test_web_chat

# Full discovery
.venv-3.12/bin/python -m unittest discover -s tests
```

| Area | Test modules |
| --- | --- |
| Agent, history, storage | `test_agent`, `test_agent_state`, `test_environment`, `test_storage`, `test_preferences` |
| Coding-agent backend | `test_planner`, `test_context_engine`, `test_repository_intelligence`, `test_coding_agent_*` |
| Core web, Chat, distributed | `test_web_foundation`, `test_web_chat`, `test_web_distributed`, `test_web_coordination`, `test_web_openapi`, `test_web_snapshot_journal` |
| Index/context worker | `test_index_worker` |
| Client Agent | `test_client_agent` |
| Task authority, runner, API | `test_production_tasks`, `test_web_production_tasks`, `test_task_reconciliation`, `test_broker_authority*` |
| Broker | `test_broker`, `test_broker_*` |
| Core–Broker transport | `test_broker_transport`, `test_broker_mtls` |
| Native prototype compatibility | `test_quota_inspector_prototype`, `test_broker_registry_owner_vfs` |
| Documentation links | `test_docs_links` |
| Single-host inventory script command-set guard | `test_single_host_inventory` (checks `scripts/single_host_inventory.sh`; does not run it on a host) |
| Development-agent configuration | `test_check_agents` |

`tests/broker_double.py` is a deterministic Broker double. Tests that use it
are protocol evidence only.

### Opt-in and environment-gated tests

These are skipped unless enabled. A skip is not a pass.

| Gate | Enables | Note |
| --- | --- | --- |
| `AGENT_CONTAINER_TESTS=1` | Local agent container test in `test_agent` | Starts a container |
| `SYNAI_RUN_CONTAINER_TESTS=1` | Core container isolation fixture in `test_web_container_isolation` | Starts a container; needs Docker and a cached image |
| `SYNAI_TEST_CONTAINER_IMAGE`, optional `SYNAI_TEST_SERVICE_UID` | `test_web_container_memory_identity` | Starts a container |
| `SYNAI_RUN_OLLAMA_SMOKE=1` with `SYNAI_OLLAMA_SMOKE_URL` and `SYNAI_OLLAMA_SMOKE_MODEL` | Live Ollama smoke test | Contacts a real endpoint |
| Built VFS extension, or `SYNAI_REQUIRE_DIRFD_VFS=1` to make its absence a failure | `test_broker_registry_owner_vfs` | Needs the native build |
| Built Rust fixture harness and native test binary | Cross-language tests in `test_quota_inspector_prototype` | Needs the Rust builds |

Container execution is outside ordinary development authorization. Do not
enable the container gates without explicit approval of the environment.

### Temporary directory constraints

- Broker fixtures validate the ownership and permissions of the temporary
  directory and every ancestor. A default `/tmp` owned by an unexpected
  account fails that check before the test's own assertions run.
- Core storage fixtures must remain outside the source checkout.
- Never loosen Broker checks, change permissions or bypass a sandbox to make
  a fixture pass. If no trusted scratch location is available, report the
  blocker and rely on CI for those cases.

The scoped rules are in
[`.github/instructions/python-tests.instructions.md`](../../.github/instructions/python-tests.instructions.md).

## Frontend

From `web/`, after `npm ci`:

```sh
npm run typecheck
npm test
npm run build
```

Playwright suites are separate and are not part of the default CI workflow:

- `npm run test:e2e` mocks HTTP and WebSocket behaviour.
- `npm run test:e2e:integration` starts the real FastAPI application, a
  built frontend and a deterministic model provider. It never contacts
  Ollama.

The reproducible, isolated container procedure for both suites is in
[Phase 13D](../milestones/phase-13/phase-13d-web-chat.md#development-and-browser-acceptance-checks).
It builds and runs a container, so it needs an environment where that is
authorized.

## Native prototypes

Each crate and the SQLite VFS has its own commands; see its README. The CI
job below is the reference sequence: per-crate `cargo test`, `build`, `fmt
--check` and `clippy -D warnings` with `--locked --offline`, then
`make -C prototypes/sqlite-dirfd-vfs test`, the protected-owner and
cross-language suites, GCC `-fanalyzer`, and AddressSanitizer and
UndefinedBehaviorSanitizer runs.

## Documentation

```sh
python scripts/check_docs.py
```

Checks every relative Markdown link and heading anchor under `README.md`,
`docs/`, `.github/` and `prototypes/`. In `README.md` and `.github/`, where
agent instructions name repository paths in code font, it also checks that
each named path exists. It reads files only and fetches no external link. The
same check runs in the Python suite as `tests/test_docs_links.py`.

```sh
python scripts/check_agents.py
```

Statically validates the development agents in `.github/agents/` and skills
in `.github/skills/`: supported Copilot frontmatter, unique names, existing
skills, and the least-privilege tool set of each role. It cannot show that
VS Code discovers the agents or that delegation works; see the
[manual acceptance checks](copilot-setup.md#manual-acceptance-checks). It
runs in the Python suite as `tests/test_check_agents.py`.

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request.

| Job | What it runs |
| --- | --- |
| `frontend` | `npm ci`, typecheck, Vitest, build (Node 22.22.1) |
| `tests` | Full `unittest` discovery from a virtual environment built on the system `/usr/bin/python3.12`, after a worker-interpreter trust preflight |
| `deterministic-native` | Rust crates, SQLite VFS, protected-owner and cross-language suites, static analyzer and sanitizers, with pinned Rust and SQLite |
| `toolcache-trust-diagnostic` | Read-only observation of the `setup-python` interpreter. Diagnostic only; it runs no tests |

`.github/workflows/phase-13d-browser.yml` runs the isolated Playwright image
on manual dispatch only.

CI is a hosted runner. A green run is offline verification at that exact
commit and nothing more.

## Reporting results

- Record exact commands, interpreter and tool versions, pass, fail and skip
  counts, and anything you could not run and why.
- Keep failed attempts in the record; do not replace them with the eventual
  pass.
- Distinguish results you executed from results reported by someone else or
  carried from an earlier commit.

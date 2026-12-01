# Configuration reference

Environment variables read by SynAI services, verified against the source at
commit `02c1ffa`. All configuration is read from the process environment;
there are no configuration files. Supply secrets through a protected
mechanism, never through source control, command-line arguments or logs.

Setting a variable never enables Agent Task execution. That is a fixed
refusal in code; see [project status](../overview/project-status.md).

## Core (`synai-web`)

Source: `synai/web/config.py`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_INITIAL_PASSWORD` | unset | Initial single-user password, 12 to 1,024 bytes. Needed only until a credential exists; remove it afterwards. Never returned by an API. |
| `SYNAI_PUBLIC_ORIGIN` | `http://127.0.0.1:8765` | The exact origin the browser uses. State-changing requests are checked against it. An `https` value enables `Secure` cookies. |
| `SYNAI_BIND_HOST` | `127.0.0.1` | Listener address. A non-loopback address requires an `https` public origin. |
| `SYNAI_PORT` | `8765` | Listener port. |
| `OLLAMA_URL`, then `OLLAMA_HOST` | `http://127.0.0.1:11434` | Ollama endpoint. Its absence does not prevent startup. |
| `SYNAI_WORKSPACES` | empty | Legacy Phase 13B registry: `key=/absolute/path` entries separated by the platform path separator. Read-only metadata; not used by logical projects or tasks. |

Not configurable by environment: the data root (`~/.synai`), session lifetime
(12 hours), request body limit (1 MiB) and concurrent request limit (64).

### Broker control listener (opt-in)

Source: `synai/web/broker_control.py`. When enabled, `synai-web` also starts
a loopback mTLS listener that the Broker calls to validate claims and
retrieve snapshots. It does not make task execution available.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_CORE_BROKER_CONTROL` | unset | Must equal `1` to enable the listener. |
| `SYNAI_CORE_BROKER_CA` | required | Trust anchor for the Broker's client certificate. |
| `SYNAI_CORE_BROKER_CERT`, `SYNAI_CORE_BROKER_KEY` | required | Core's server certificate and private key. |
| `SYNAI_CORE_BROKER_SIGNING_KEY` | required | 64 hexadecimal characters: the secret 32-byte Ed25519 private seed used to sign claims. |
| `SYNAI_CORE_BROKER_DEPLOYMENT_ID` | required | Deployment identifier bound into claims: 32 lowercase hexadecimal characters. |
| `SYNAI_CORE_BROKER_PORT` | `8767` | Control listener port. Must differ from `SYNAI_PORT`. |
| `SYNAI_CORE_BROKER_EXECUTION_TARGETS` | unset | Comma-separated `target_id:image_digest:image_profile:resource_profile`, at most 8. Without targets every production claim fails closed. |
| `SYNAI_CORE_BROKER_TEST_MODE`, `SYNAI_CORE_BROKER_TEST_TOKEN` | unset | Synthetic integration gate for tests. Refused in combination with execution targets. Never a production credential. |

### Core→Broker transport (not constructed by any launcher)

Source: `synai/web/broker_transport.py`. `BrokerTransportConfig.from_env()`
reads these, but no application code calls it. Listed for completeness; see
[13F-C](../milestones/phase-13/phase-13f-c-broker-transport.md#configuration)
for credential-file requirements.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_CORE_BROKER_TRANSPORT_CA` | required | Only trust anchor for the Broker server certificate. |
| `SYNAI_CORE_BROKER_CLIENT_CERT`, `SYNAI_CORE_BROKER_CLIENT_KEY` | required | Core's client certificate and key. |
| `SYNAI_CORE_BROKER_TRANSPORT_CRL` | unset | Optional CRL for the Broker leaf certificate. |
| `SYNAI_CORE_BROKER_ENDPOINT_HOST` | `127.0.0.1` | Loopback IP literal of the Broker. |
| `SYNAI_CORE_BROKER_ENDPOINT_PORT` | `8766` | Broker port. |
| `SYNAI_CORE_BROKER_SERVER_NAME` | host | Identity the Broker certificate must carry. |

### Legacy local-agent settings

Source: `synai/config.py`. These configure the retained local agent settings
object. The standalone local container backend they describe is not wired
into Core, but Core validates the settings at startup, so an invalid value
stops `synai-web`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGENT_REQUEST_TIMEOUT`, then `BENCHMARK_REQUEST_TIMEOUT` | `1200` | Provider request timeout in seconds. |
| `AGENT_RUNTIME` | `docker` | Runtime for the standalone local sandbox. |
| `AGENT_IMAGE` | `python:3.12-slim` | Image for the standalone local sandbox. |

## Client Agent (`synai-client`)

Source: `synai/client/state.py`. The Core origin, device identity and local
bindings are stored by `synai-client setup`, `pair` and `workspace add`; see
the [Client Agent guide](../milestones/phase-13/phase-13e-client-agent.md).

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_CLIENT_HOME` | `~/.config/synai-client` | Absolute path of the client state directory. Must be user-owned, mode `0700`. |

## Sandbox Broker (`synai-broker`)

Source: `synai/broker/config.py`. A complete, valid configuration is
necessary but not sufficient to start the Broker: startup also requires a
provisioned, inspector-verified `broker_logs` storage role, which does not
exist anywhere today, and a started Broker would still refuse execution.
Provisioning any of
this on a real host needs explicit operator approval; see the
[unexecuted provisioning procedure](../milestones/phase-13/phase-13f-a-sandbox-broker.md#operator-provisioning-procedure-not-executed).

Required:

| Variable | Meaning |
| --- | --- |
| `SYNAI_BROKER_STATE_DIR` | Broker-only state directory. |
| `SYNAI_BROKER_CORE_UID` | UID of the Core identity; must differ from the Broker's. |
| `SYNAI_BROKER_IMAGE`, `SYNAI_BROKER_IMAGE_DIGEST` | Operator-approved, digest-pinned task image. |
| `SYNAI_BROKER_CLAIM_PUBLIC_KEY` | Core's Ed25519 claim verification key. |
| `SYNAI_BROKER_CORE_CA` | Trust anchor for Core's client certificate. |
| `SYNAI_BROKER_CERT`, `SYNAI_BROKER_KEY` | Broker certificate and private key. |

Optional:

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_BROKER_PORT` | `8766` | Loopback mTLS listener port. |
| `SYNAI_CORE_BROKER_PORT` | `8767` | Core control listener port to call. |
| `SYNAI_BROKER_PODMAN` | `podman` | Runtime binary. |
| `SYNAI_BROKER_SERVICE_GID` | effective GID | Service group; must equal the effective GID. |
| `SYNAI_BROKER_MAX_ACTIVE_TASKS` | `1` | Concurrent task ceiling. |
| `SYNAI_BROKER_QUOTA_SLOTS`, `SYNAI_BROKER_STORAGE_ROLES` | empty | JSON arrays: pre-provisioned quota slots and the bounded storage-role inventory. Without a verified `broker_logs` role the Broker does not start. |
| `SYNAI_BROKER_INSPECTOR_SOCKET`, `SYNAI_BROKER_INSPECTOR_UID`, `SYNAI_BROKER_INSPECTOR_GID` | unset, `0`, `0` | Storage inspector endpoint and expected peer identity. |
| `SYNAI_BROKER_STORAGE_WATCHDOG_INTERVAL_SECONDS` | `1.0` | Storage watchdog period. |
| `SYNAI_BROKER_QUOTA_VOLUME_BYTES`, `SYNAI_BROKER_QUOTA_VOLUME_INODES` | 16 GiB, 262,144 | Quota volume size. |
| `SYNAI_BROKER_QUOTA_RESERVE_BYTES`, `SYNAI_BROKER_QUOTA_RESERVE_INODES` | 8 GiB, 16,384 | Continuous reserve. |
| `SYNAI_BROKER_STORAGE_CONFIG_DIGEST`, `SYNAI_BROKER_CONTAINERS_CONFIG_DIGEST` | unset | Expected digests of the Podman storage and containers configuration. |

The fixed resource profile (`python-small`: 1 CPU, 1 GiB memory, 128 PIDs,
128 MiB workspace, 300 s per operation, 1 MiB output) is defined in source,
not by environment.

## Frontend development

| Variable | Default | Meaning |
| --- | --- | --- |
| `SYNAI_API_TARGET` | `http://127.0.0.1:8765` | Where the Vite development server forwards `/api`. |

## Test gates

Opt-in test variables are listed in
[testing](../development/testing.md#opt-in-and-environment-gated-tests).

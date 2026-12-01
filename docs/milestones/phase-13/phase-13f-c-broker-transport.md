# Phase 13F-C: production Core-to-Broker mTLS transport

> **Milestone record (Phase 13F-C, 2026-11).** Current state: [project status](../../overview/project-status.md).

**Status: offline protocol integration implemented and deterministically
tested. Not wired to any route, UI, CLI or app factory. Host isolation is not
accepted, no real-host handshake evidence exists, and production Agent Tasks
are not enabled. Production Broker is NO-GO.**

Builds on [Phase 13F-B](phase-13f-b-production-task-authority.md); it covers
the offline part of first-task prerequisite 3.

## Components

| Component | Contract |
| --- | --- |
| `synai/web/broker_transport.py` — `MutualTLSBrokerTransport`, `BrokerTransportConfig` | A concrete `BrokerTransport` for `BrokerExecutionAdapter`. It uses only the existing `POST /v1/tasks/{task_id}/operations` v1 protocol; there is no other execution API. |
| `synai/web/broker_adapter.py` — `BrokerTransportInterrupted` | Failure after dispatch. The adapter records it as `uncertain` with a bounded code and raises `BrokerOutcomeUnknown`. The adapter refuses a transport whose `pre_dispatch_timeout` is not below its operation timeout. |
| `synai/web/broker_control.py` — `build_production_task_authority`, `SYNAI_CORE_BROKER_EXECUTION_TARGETS` | Production authority wiring for the Core Broker control app. |
| `synai/web/credentials.py` | Shared credential-file standard for the Core Broker control app and the transport. |
| `synai/web/broker_authority.py` — `record_operation_state(expected_states=...)` | Lets the adapter fail only a claim that is still `issued`. |
| `synai/broker/core_client.py` | Defect fix (see [Broker client certificate fix](#broker-client-certificate-fix)). |

## Configuration

`BrokerTransportConfig.from_env()`. Nothing in application code calls it yet.

| Variable | Meaning |
| --- | --- |
| `SYNAI_CORE_BROKER_TRANSPORT_CA` | Required. The only trust anchor for the Broker server certificate. |
| `SYNAI_CORE_BROKER_CLIENT_CERT` | Required. The Core client certificate. |
| `SYNAI_CORE_BROKER_CLIENT_KEY` | Required. The Core client private key. |
| `SYNAI_CORE_BROKER_TRANSPORT_CRL` | Optional. CRL checked against the Broker leaf certificate. |
| `SYNAI_CORE_BROKER_ENDPOINT_HOST` | Optional. A loopback IP literal; defaults to `127.0.0.1`. |
| `SYNAI_CORE_BROKER_ENDPOINT_PORT` | Optional. Defaults to `8766`. |
| `SYNAI_CORE_BROKER_SERVER_NAME` | Optional. The DNS or IP identity the Broker certificate must carry; defaults to the host. |

**Credential files.** `synai/web/credentials.py` applies one standard to both
the transport and the Core Broker control app:

- Each file is opened `O_NOFOLLOW` relative to a descriptor of its checked
  parent directory, and is checked with `fstat`.
- No ancestor directory may be group- or world-writable unless it is sticky.
- Each must be a non-empty regular file of at most 1 MiB.
- The file and its parent directory must be owned by the effective UID or root
  and must not be group- or world-writable.
- The private key must be owned by the effective UID and have no group or
  other permission bits.
- The CA is loaded from the exact bytes that were checked, and must contain
  only `CERTIFICATE` PEM blocks.
- The CRL file must contain only `X509 CRL` blocks. Each CRL must be issued and
  signed by the configured CA. It is then loaded from a private copy, so a
  certificate smuggled into the CRL file can never become a trust anchor.
  The trust-store counts are compared before and after the load, so a
  substituted copy cannot add anchors either.

**Credential limits.**

- Ancestor directory *ownership* is not enforced. Sticky world-writable
  ancestors such as `/tmp` are allowed, and a sandbox may map root to an
  overflow UID. Host qualification must place credentials in an operator- or
  root-owned tree.
- The client chain, and the Core control app CA consumed by uvicorn, are
  reopened by path after the check.
- The operator CRL is loaded once at construction. An expired CRL fails
  closed, and a new revocation needs a restart. Certificates and
keys are never in source; the tests generate their PKI at runtime.

**Endpoint.** The endpoint is fixed by the operator. The model never supplies
a URL, socket or shell.

## Trust model

**Core → Broker.**

- TLS 1.3 only, `CERT_REQUIRED` and hostname checking.
- `VERIFY_X509_STRICT` is set and partial chains are refused.
- Only the configured CA is trusted.
- An optional leaf CRL is checked.
- The configured Core client chain is presented.
- When `server_name` is set, SNI and the identity check use it; otherwise the
  loopback IP SAN is verified.

**Broker → Core.** `CoreBrokerClient` now builds an explicit context: Core CA
only, hostname checking, and the Broker client chain.

**Not covered.** The uvicorn Broker server cannot check a CRL for Core client
certificates. Revocation of a Core client certificate requires replacing the
CA or the certificate.

## Broker client certificate fix

httpx 0.29 returns early when `verify` is a path string, which silently
ignores `cert=`. As a result, the Broker never presented its client
certificate to the Core control endpoint, and every Broker→Core claim
validation failed closed as `core_authority_unavailable`.

The real-HTTP lifecycle tests exposed this. The fix uses an explicit
`SSLContext`. The existing tests covered only Core→Broker, so they did not
detect it.

## Request phases and classification

Operations are serialized, one in flight per transport.

| Phase | Failure | Classification |
| --- | --- | --- |
| Encode | Wrong version, invalid task id, non-canonical JSON, request over 2 MiB | `BrokerTransportUnavailable` (`broker_request_invalid` or `broker_request_too_large`); nothing sent |
| Pre-dispatch | Lock wait, TLS handshake or `GET /health` probe fails within `pre_dispatch_timeout`. This includes TLS 1.3 client-certificate rejection, which surfaces only after the handshake. | `BrokerTransportUnavailable`; the claim is failed (from `issued` only) and the slot released |
| Dispatch | Non-200 reply | `BrokerTransportRejected`. The adapter consults the Core claim state: `issued` or `failed` means refused, anything else means `uncertain`. The local fail transition applies only to a claim that is still `issued`; if a delayed Broker running mark wins the race, the outcome is `uncertain`. |
| Dispatch | Timeout, connection loss, truncated reply, oversized reply (over 2 MiB, streamed), non-JSON reply, duplicate keys or NaN, Content-Length mismatch, cancellation, transport shutdown | `uncertain` |

**Probe limits.** The probe detects early only a client-certificate rejection on
the connection it used. If the POST must open a fresh connection, for example
after the keep-alive expired, a rejection there surfaces as a read error. That
is classified `uncertain`: safe, but it holds the slot.

**Redirects.** Redirects are never followed; a 3xx is a rejection.

**Retries.** There are no automatic retries: `retries=0`, no redirect
following and no environment proxies.

**Timeouts.** The defaults are:

| Timeout | Default |
| --- | --- |
| Connect | 3 s |
| Read | 30 s |
| Write | 10 s |
| Pre-dispatch | 5 s |
| Overall operation | 55 s |

Every timeout is bounded to 600 s. The runner's C1 budget still refuses
`2 × operation_timeout > 300 s`.

**Shutdown.** `aclose()` cancels in-flight exchanges, which then report
`broker_transport_shutdown` (uncertain). It closes the connection pool, and
later calls are refused before sending.

**Uncertain outcomes.** An uncertain outcome:

- is recorded durably;
- keeps the global execution slot;
- fences other tasks;
- cannot be resumed or replayed;
- reconciles only from durable Core-recorded results.

Replayed claims are refused twice over: by the Broker's replay set, and by
Core, because a closed claim fails `stale_fence`.

## Production authority wiring

`BrokerControlConfig.execution_targets` is parsed from
`SYNAI_CORE_BROKER_EXECUTION_TARGETS`. The format is a comma-separated list of
`target_id:image_digest:image_profile:resource_profile`, at most 8, with
duplicates refused.

**When targets are configured,** the control app passes a
`ProductionTaskAuthority` (database plus default `AutonomyPolicy`) to
`CoreBrokerAuthority`. Production claims therefore come only from persisted,
approved SUPERVISED tasks. Claim issuance, live validation, the running mark
and result recording each recheck:

- plan, snapshot and policy;
- route and target;
- approval and lease.

The existing claim signer, fencing and revocation are reused unchanged.
Core samples lease and claim expiration after acquiring the SQLite write lock.
Broker preparation rechecks live authority after snapshot retrieval and before
staging; a monitor-owned cancellation fence also prevents a cancellation-
resistant retrieval from starting staging. These are deterministic offline
guards, not real-host containment evidence.

**Without targets,** the authority is `None` and every production claim fails
closed (`stale_fence`).

**Test token.** The synthetic integration token is mutually exclusive with
targets: configuring both raises `ValueError`. It never becomes a production
credential.

**Reachability.** Constructing a transport does not make execution reachable:
no route, Chat path, UI, CLI or app factory constructs the transport, the
adapter or the runner. A boundary test asserts this.

## Reconciliation exchange (13F-D)

`MutualTLSBrokerTransport.reconcile(request, signature)` currently refuses
before dispatch with `broker_peer_pinning_unavailable`. A loopback mTLS
regression test demonstrated that checking the leaf after receiving a response
allows a differently pinned, CA/hostname-valid peer to receive the signed
request first. A health probe cannot prove that a later POST uses the same
connection. Restoring this path requires a reviewed leaf-pin check on the
actual TLS stream before any request bytes are sent. The ordinary operation
transport is unchanged and remains unreachable from production task routes.
`DisabledBrokerTransport.reconcile` fails closed with
`production_broker_not_qualified`. See
[Phase 13F-D](phase-13f-d-reconciliation.md).

## Evidence class

`tests/test_broker_transport.py` uses real loopback TLS sockets, runtime test
PKI, the real Core control app and the real Broker FastAPI app (`create_app`)
under uvicorn. The Broker app is backed by a disposable service whose
execution is the deterministic `tests/broker_double.py`. A raw scripted TLS
server provides wire faults.

This is **protocol-integration evidence only**. It is not real
`BrokerService`, container, isolation, storage, cleanup or real-host handshake
evidence. No Podman process is started.

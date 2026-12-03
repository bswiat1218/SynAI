# Phase 13: single-host qualification plan

**Status: plan with implementation-ready designs of record for packages A
and 0; nothing in it is implemented, executed, accepted or authorized.**
Written 2026-12-03 at `8aa8e1d`; revised 2026-12-03 at `d510af6` after the
owner adopted the single-host path as the product development target and
approved ADR 0008 as a conditional engineering direction (see the
[decision record](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03)).
It breaks the [single-host path](single-host-phase-13.md) into engineering
packages and host qualification campaigns. It is not an acceptance record,
does not amend the [A.5 matrix](../../security/phase-13f-a5-acceptance.md),
and does not authorize any host change. The designs of record were reviewed
only by agents of one model family; they are not independently reviewed.
Production Broker and Agent Task execution remain **NO-GO**. Current state:
[project status](../../overview/project-status.md). Evidence: the
[`d510af6` verification entry](../../history/verification/phase-13-verification.md#single-host-decision-record-and-package-a-and-0-design-review-at-d510af6--2026-12-03)
and the earlier
[`8aa8e1d` entry](../../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03).

The runtime design these packages implement is
[ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md),
an owner-approved, conditional engineering direction that is **not
security-accepted**. Its 14 mandatory conditions are not repeated here.

## Engineering packages

Dependency order: **A → 0 → B → C → D**. Package A can run in parallel with
the package 0 design freeze. Client patch application (Phase 13G) is not in
these packages.

Every package needs deterministic offline tests first and an independent
security review. No package removes an existing readiness refusal.

### Package A: stream-bound mTLS identity

Closes the design gap that keeps real mTLS reconciliation refused
(`broker_peer_pinning_unavailable`).

- **Reuse:** the TLS context in `synai/web/broker_transport.py`
  (`build_client_ssl_context`, lines 170–202: CA validation, hostname check,
  TLS restrictions); the bounded timeouts; the sent/uncertain classification;
  the existing `reconcile` refusal (lines 269–273).
- **Missing:**
  - a custom connection, for example via `ssl.SSLObject` or a transport-level
    handshake hook, that verifies the leaf certificate SHA-256 pin on the
    exact stream after the handshake and before any request byte is written;
  - no connection reuse across identity checks; session resumption disabled;
  - `server_hostname` is the configured `server_name`, never the pin;
  - "sent" is marked before the first POST write;
  - a bounded h11 `max_incomplete_event_size`;
  - pinning extended to `submit` before any production dispatch.
- **Deterministic tests:** a CA-valid but wrongly pinned peer is rejected
  with zero request bytes sent; connection replacement between probe and POST
  is detected; a pinned peer succeeds; hostname mismatch; timeout and
  uncertain-outcome classification preserved.
- **Trust assumptions:** the CA and the pin are provisioned correctly.
- **Files:** `synai/web/broker_transport.py`, possibly
  `synai/web/task_reconciliation.py` and the wiring,
  `tests/test_broker_transport.py`.
- **Host evidence:** campaign 6.

#### Package A implementation-ready scope (design of record)

Recorded 2026-12-03 at `d510af6` from the Architect design report, with the
Security Auditor's corrections F1–F7 integrated. Round 2 re-review found no
Medium-or-higher issue; the round-3 edits (ADR conditions 3, 4, 6, 9, 12 and
the Package 0 design of record) and the 2026-12-03 post-commit wording fix to
exec admission have not been re-reviewed. Static design only; nothing
is implemented. The httpx client is replaced; `pyproject.toml` does not
declare h11 today, which is only a transitive dependency.

**Mechanism.** `asyncio.open_connection` (plain TCP to the loopback IP
literal) → `StreamWriter.start_tls` with `server_hostname` set to the expected
identity (`server_name` or host, **never the pin**) → require TLS 1.3 and
`session_reused is False` → `hmac.compare_digest` of the SHA-256 of
`getpeercert(binary_form=True)` against the configured pin → h11 framing.
One connection per exchange: pin check, `GET /health` probe (keep-alive),
POST (`connection: close`), abort. No pooling and no reuse. The pin is
checked before any application byte, so a wrong-pin peer receives none; the
probe only proves, on the same stream, that the server accepted Core's client
certificate (under TLS 1.3 the server checks it after the client's handshake
completes).

**Interfaces** (in `synai/web/broker_transport.py` unless stated):

- `BrokerTransportConfig.broker_leaf_sha256`: required, exactly 64 lowercase
  hex characters (the SHA-256 of the Broker leaf DER), read from
  `SYNAI_CORE_BROKER_LEAF_SHA256`. Missing or malformed values make
  `validate()` raise, so the transport cannot be built. A pin equal to a
  configured CA or the Core client certificate fingerprint is rejected.
- `build_client_ssl_context` additionally sets `ssl.OP_NO_TICKET`.
- `_PinnedConnection` with `open`, `exchange(…, before_write=…)` and an
  idempotent `abort`. The only `writer.write` is in `exchange`, and the object
  exists only after the pin comparison.
- `MutualTLSBrokerTransport._reconcile_exchange`: the pinned reconciliation
  path, reachable from tests only while the refusal stays.
- h11 response-head bound `MAX_RESPONSE_HEAD_BYTES` = 16 KiB; reconciliation
  reply bound 256 KiB.
- **F5:** the transport protocol exposes `pinned_identity`. Every transport
  other than `DisabledBrokerTransport` must expose it and match
  `broker_identity` (`compare_digest`). The check runs eagerly in
  `create_broker_control_app` and in the `TaskReconciliationService`
  constructor, so a wrapper cannot bypass it.
- **F6:** explicit exception mapping in `open()`: `getpeercert` returning
  `None` is a pin mismatch; `OSError`, `ssl.SSLError`, version or resumption
  failures and probe h11 errors map to `BrokerTransportUnavailable` codes. A
  pin mismatch gets a distinct audit record.
- **F3:** after the probe, h11 `trailing_data` must equal `(b"", False)` and
  the `StreamReader` buffer must be empty before `before_write`; otherwise
  `broker_probe_invalid` (not sent). Unsolicited bytes received before the
  probe response are rejected.
- **F4:** a response with both `Transfer-Encoding: chunked` and
  `Content-Length` is rejected. The early rejection of a declared length
  above the maximum stays. 1xx and unframed (read-until-close) responses are
  malformed.

**Dispatch classification.** The transport never retries.

| Point of failure | Outcome | Code |
| --- | --- | --- |
| Anything before `before_write`: connect, handshake, CA, hostname, TLS version, resumption, client-certificate rejection, probe failure or leftover probe bytes, local close | `not_sent` (`BrokerTransportUnavailable`) | `broker_unreachable`, `broker_connect_timeout`, `broker_probe_invalid`, `broker_transport_closed`, `broker_request_invalid` |
| Pin mismatch | `not_sent`, zero bytes sent; a security event, no automatic retry | `broker_peer_pin_mismatch` (new) |
| Anything after `before_write`: write error, write, read or total timeout, malformed, oversized or truncated reply, close without close_notify before framing completes | `uncertain`; never retried | `broker_connection_lost`, `broker_reply_malformed`, `broker_reply_oversized`, `broker_reply_truncated`, `TimeoutError` |
| Well-formed non-200 reply | `failed_response` | Broker code, `broker_rejected`, `broker_redirect_refused` |

A close without close_notify after a completely framed response is accepted;
truncation detection rests on HTTP framing.

**Dependency.** Declare h11 directly, `>=0.16,<0.17`. This needs owner
acknowledgement.

**Affected files:** `synai/web/broker_transport.py`,
`synai/web/task_reconciliation.py`, `synai/web/broker_control.py`,
`pyproject.toml`, `tests/test_broker_transport.py`,
`docs/operations/configuration.md`,
`docs/milestones/phase-13/phase-13f-c-broker-transport.md`.

**Deterministic tests** (`tests/test_broker_transport.py`; fixtures add a
CA-valid, hostname-valid `broker_alt` leaf with a different key and a
`CountingTlsServer` recording accepts, handshakes, application bytes after
the handshake and `session_reused`):

1. Wrong pin, `submit`: refused with `broker_peer_pin_mismatch`; the adapter
   outcome is unavailable with the claim failed. **F2:** the counting server
   reads to EOF and records zero application bytes; handshakes == 1;
   client-side spies on `SSLObject.write` or the transport write, and on
   `before_write`, record zero calls.
2. Wrong pin through `_reconcile_exchange`, with the same F2 assertions.
3. Matching pin: `submit` and `_reconcile_exchange` succeed, the observed
   peer equals the pin, and the existing lifecycle test still passes.
4. Probe and POST share one connection; accepts == 1 per exchange.
5. Probe answered with `connection: close`: not sent; zero POST bytes.
6. **F1, connection replacement:** the probe is answered, then the server
   closes or is replaced before the POST. Expect **uncertain**, with
   `dispatch.sent` True, zero application bytes at the wrong-pin peer, and
   `asyncio.open_connection` called exactly once. A second case, a
   **listener swapped between two exchanges**: the second exchange
   reconnects and re-handshakes (accepts == 2) and is refused with
   `broker_peer_pin_mismatch` and zero bytes.
7. Hostname mismatch, wrong IP, expired server certificate and a TLS 1.2-only
   peer: not sent, zero bytes.
8. Untrusted or expired client certificate: not sent (rejection seen during
   the probe).
9. Timeouts per phase (connect, handshake, probe, write, read, total), each
   asserting `dispatch.sent` and the elapsed-time bound.
10. Oversized header (bounded client buffer) and oversized body: uncertain,
    `broker_reply_oversized`.
11. Unframed and 1xx replies malformed; close without close_notify in the
    three framing states; **F3** leftover probe bytes and unsolicited bytes
    before the probe reply give `broker_probe_invalid`; **F4**
    chunked-plus-Content-Length rejected.
12. No session resumption across two exchanges; `OP_NO_TICKET` set.
13. Pin configuration: missing, uppercase, colon-separated, 63 characters,
    equal to the CA or client-certificate fingerprint; `from_env` requires
    the variable. **F6:** `getpeercert` returning `None` is a mismatch, each
    mapped exception gives its code, and the mismatch audit record is
    distinct.
14. **F5:** `create_broker_control_app` and the `TaskReconciliationService`
    constructor refuse a transport whose `pinned_identity` differs from
    `broker_identity`, including through a wrapper.
15. Keep `test_reconciliation_refuses_before_dispatch_without_stream_leaf_pinning`
    with pins equal to each identity tested, and rewrite its assertions on
    the removed private httpx client. **F7:** `reconcile` and
    `request_evidence` raise with `asyncio.open_connection` patched and
    called 0 times, and listener accepts == 0.
    `test_transport_is_not_reachable_from_routes_chat_or_entrypoints` stays
    unchanged.

Additional tests from the informational findings: a re-issued certificate
with the same key and a different certificate fails the pin (the pin is on
the leaf DER); with `HTTPS_PROXY` or `ALL_PROXY` set, the transport still
connects only to the configured host and port.

**Stated trust assumptions.** The CA and pin are provisioned correctly. In
TLS 1.3, a CA-valid wrong-pin peer still sees Core's client certificate.
`OP_NO_TICKET` is defence in depth; the controls are that no `session=` is
passed and that `session_reused` is asserted False. Re-issuing the Broker
certificate changes the pin, and rotation uses a single pin with downtime.

**Refusals that stay unchanged** (Package A enables nothing):

1. `MutualTLSBrokerTransport.reconcile` keeps raising
   `broker_peer_pinning_unavailable`.
2. `TaskReconciliationService.request_evidence` still refuses for the mTLS
   transport before the write-ahead, and for a missing identity or the
   disabled transport.
3. `inspect()` still reports `broker_evidence: False` for the mTLS transport.
4. `create_broker_control_app` still defaults to `DisabledBrokerTransport`,
   and nothing in production constructs the mTLS transport.
5. `DisabledBrokerTransport` keeps returning `production_broker_not_qualified`,
   and all Broker readiness refusals stay.

**Owner decisions** (recommendations from the design report):

- keep both reconcile refusals (recommended);
- keep the refusal code name `broker_peer_pinning_unavailable` (recommended);
- a single pin with downtime rotation (recommended);
- acknowledge h11 as a direct dependency.

**Review and host evidence.** An independent security review by a human or a
model outside the authoring family; a separate agent call does not count. It
confirms that the only write is reachable only after the pin comparison,
that `server_hostname` is never the pin, that `before_write` precedes the
first POST byte, that no session is reused, that the h11 bound is set, that
every exception path matches the table above, and that every refusal above
is intact. Campaign 6 (separately approved; not run) uses the real
`BrokerService`: a pinned handshake and probe with the observed fingerprint
equal to the pin; a CA-valid, hostname-valid wrong-pin listener whose own
counter shows zero application bytes; a TLS 1.2 peer and an expired leaf
refused; `session_reused` False; the commit, `ssl.OPENSSL_VERSION`, h11
version and public fingerprints recorded; the test PKI removed afterwards.
Fixture results are offline evidence only.

### Package 0: tmpfs workspace runtime adapter

Implements ADR 0008 conditions 2–12 and 14 and folds in the latent
create-policy findings in `create_arguments` (`synai/broker/runtime.py:260-283`).

- **Reuse:** `RootlessPodmanRuntime`, snapshot staging and manifest digests,
  the registry state machine, the artifact envelope.
- **Missing:** the create-argument changes (ADR conditions 2–8); the reaping
  init; the `synai-workspace` helper and image; frame import and export; host
  quiescence; the new registry states; the
  `tmpfs_workspace_acceptance_pending` refusal.
- **Deterministic tests:** argument and policy-digest tests (`repr(profile)`
  is in the policy digest, so changing the profile invalidates existing
  registries with `registry_identity_mismatch`); frame parser fuzz and
  adversarial cases; state-machine and crash-point tests.
- **Files:** `synai/broker/runtime.py`, `synai/broker/registry.py`,
  `synai/broker/app.py` (the `collect` branch, lines 1632–1690), new helper and image
  files.
- **Review:** includes the independent export-parser review (ADR condition 9;
  condition 6 before the 2026-12-03 revision).
- **Host evidence:** campaigns 3 and 4.

#### Package 0 implementation-ready scope (design of record)

Recorded 2026-12-03 at `d510af6` from the Architect design report, with the
Security Auditor's corrections (M1–M7, L1–L7) integrated. Round 2 re-review
found no Medium-or-higher issue; the round-3 edits (ADR conditions 3, 4, 6,
9, 12 and the Package 0 design of record) and the 2026-12-03 post-commit
wording fix to exec admission have not been re-reviewed. Static design
only; nothing is implemented. Statements about kernel and Podman behaviour
are **Assumptions** until campaign 3 and 4 evidence exists; if any fails,
the refusal stays (ADR 0008, "Feasibility is conditional").

**Identities and mapping.** `--uidmap 0:1:65534 --gidmap 0:1:65534`; no
`keep-id`, `--userns`, `--group-add` or `keep-groups`. The Broker account
(B) is excluded from the container map (option (a)); "mapped but unusable"
(option (b)) is rejected. Container ID 65534 is therefore never mapped and
only ever means overflow; the image owns no files as 65534 and its
`/etc/group` has no member lists. Roles, with no supplementary groups:

| Role | uid:gid | Runs |
| --- | --- | --- |
| init | 65530:65530 | PID 1, `/usr/bin/python3 -I -S -B /usr/libexec/synai/synai-init`; only reaps; never forks, execs or reads input |
| helper | 65531:65531 | `synai-workspace export`: the import readback (the only export before `QUIESCED`), then task-result export only after `QUIESCED` |
| task | 65532:65532 | `synai-workspace import` before any untrusted code, then every task exec |

The workspace root is `uid=65532,gid=65531,mode=2750`, so task files inherit
group 65531 and the helper reads them through group bits without any
capability. A task that removes group access makes export fail closed
(denial of service only).

**Helper and init.** Stdlib-only Python, root-owned mode 0555 on the
read-only rootfs, run as `python3 -I -S -B`; no subprocess, no network, no
ctypes in init. Integrity comes from the digest-pinned image and the
`synai.helper.sha256` and `synai.init.sha256` labels, which must equal Broker
constants; the helper's self-reported hash is never evidence.

**Frame protocol.** `u8 type | u32 BE length | payload`; at most 1 MiB +
4 KiB per FILE frame and 1 MiB per JSON frame; bounded stdout, stderr at most
16 KiB, 60 s deadline.

- *Import* (stdin, helper as 65532, before any untrusted exec): `MANIFEST`
  (its SHA-256 must equal the snapshot digest), `FILE` (path, size, SHA-256,
  data), `END`. The helper requires an empty `/workspace`, creates entries
  with `O_CREAT|O_EXCL|O_NOFOLLOW` and checks each against the manifest.
  `IMPORT_VERIFIED` additionally needs an immediate, host-validated export
  readback with zero changed files. This readback is the only export
  permitted before `QUIESCED`: it runs as helper 65531 through
  `podman exec --user 65531:65531`, after the 65532 import exec has exited
  and before any untrusted exec, and the host process set must be {init}
  plus at most one 65531 process, otherwise quarantine.
- *Export* (stdout, helper as 65531; task-result export only after
  `QUIESCED`): `READY`, then a depth-first walk in
  bytewise order of `DIR` and `FILE` frames, parents first, then `END` with
  counts, total bytes and a listing digest. The Broker recomputes everything
  and treats helper-reported values only as consistency checks.
- *Limits* (L2): the existing snapshot limits, 500 files, 1 MiB per file,
  64 MiB total, depth 16, 512-character paths, `MAX_DIRECTORIES` 500 and
  `MAX_TREE_INODES` 1002 (`synai/broker/snapshots.py:20-26`). The tmpfs
  `nr_inodes=4096` is only a ceiling. Result envelope at most 8 MiB, in a new
  `ResourceProfile.result_bytes`; larger output fails with
  `artifact_output_limit` and is never truncated.
- *Names* (L3): the Broker decodes names as strict UTF-8, rejecting
  surrogates, before `validate_relative_path`; no control characters, `\`,
  `.` or `..`; NFC; casefold collisions rejected.
- *Helper opens* (L3): `O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_NOCTTY`, then the
  `fstat` (dev, ino) must equal the `lstat`.
- *Export rejects:* symlinks, FIFOs, sockets and devices; `nlink > 1` for
  non-directories only; sparse files; owner other than 65532 or group other
  than 65531; setuid, setgid or sticky files and setuid or sticky directories
  (setgid directories are expected); files without group read or directories
  without group r-x; any xattr or ACL; a mount crossing; an identity change
  during a read (which also quarantines); every limit breach; and any frame
  error: unknown type, oversize, truncation, bytes after `END`, missing or
  duplicate `END`, out-of-order or duplicate paths, a file used as a parent,
  hash, size, count or listing mismatch, or a non-zero helper exit.

**Exact create arguments** (flag availability is an Assumption checked
against the pinned Podman version, OQ-3):

```
create --name synai-task-<alloc> --pull never
 --label synai.broker.allocation=<alloc> --label synai.broker.task=<task>
 --label synai.broker.image-digest=<hex> --label synai.broker.snapshot-digest=<hex>
 --uidmap 0:1:65534 --gidmap 0:1:65534 --user 65530:65530
 --cgroupns private --ipc none --network none --no-hosts --http-proxy=false --systemd false
 --no-healthcheck --restart=no
 --read-only --read-only-tmpfs=false
 --tmpfs /workspace:rw,nosuid,nodev,noexec,notmpcopyup,size=128m,nr_inodes=4096,mode=2750,uid=65532,gid=65531
 --tmpfs /tmp:rw,nosuid,nodev,noexec,notmpcopyup,size=64m,nr_inodes=4096,mode=1777
 --cap-drop ALL --security-opt no-new-privileges
 --security-opt seccomp=/usr/share/containers/seccomp.json
 --memory 1073741824 --memory-swap 1073741824 --cpus 1 --pids-limit 128
 --ulimit core=0:0 --ulimit nofile=1024:1024 --ulimit msgqueue=0:0 --umask 0022
 --log-driver none --workdir /
 --entrypoint '["/usr/bin/python3","-I","-S","-B","/usr/libexec/synai/synai-init"]'
 <image>@sha256:<digest>
```

No `--userns`, `-v`, `--mount`, `--volumes-from`, `--device`, `--group-add`,
`--init`, `--privileged` or `--cap-add`. Every exec passes explicit `--user`
and `--workdir`. `noexec` on `/workspace` is open owner decision D-2. The
seccomp profile content is pinned, not only its hash, and the decision on
denying `CLONE_NEWUSER` and io_uring is tested (L4).

**Inspect checks** (extending `synai/broker/runtime.py` inspect validation):
UID and GID maps equal the above; `GroupAdd` empty; `IpcMode` none;
`MemorySwap` equals `Memory`; `CgroupnsMode` private; no `Config.Healthcheck`
and restart policy `no` (M1); exactly the two tmpfs mounts with their
options and no bind; `Config.User` 65530:65530; ulimits and entrypoint equal.

**Resource verification** from the host cgroup: `memory.max` 1 GiB,
`memory.swap.max` 0, `memory.events` and `memory.stat shmem`; `pids.max` 128
and `pids.events`; `cpu.max` `100000 100000` and `cpu.stat`;
`cgroup.controllers` including cpu, memory and pids; tmpfs size and
`nr_inodes` from `/proc/<init>/mountinfo`; `kernel.overflowuid` and
`overflowgid` equal 65534 as a readiness check (L1). Delegation under the
Broker account's user manager, swap accounting and the cgroup layout are host
facts.

**Quiescence sequence** (under the per-task containment lock, inside
`complete`):

0. At start: locate init by inspect, `pidfd_open`, read start ticks, status,
   cgroup (recording the cgroup inode) and `NSpid`, confirm liveness, record
   in `STARTED`.
1. Write-ahead `QUIESCING`. Untrusted task execs (`execute` operations,
   `--user 65532`) are admitted only from `running`. The only trusted execs,
   each in a single state: (a) the 65532 import exec of
   `synai-workspace import`, only in `started`, before any untrusted exec;
   (b) the 65531 import readback, only in `started`, after (a) has exited
   and before `import_verified`; (c) the 65531 task-result export, only in
   `quiesced`. Every other exec in any other state is refused. The existing
   operation-custody rule excludes in-band operations.
2. **Drain proof** (M1): no unresolved `ChildProcesses`; no exec sessions in
   version-pinned `podman inspect`; no host `conmon` or `crun exec` for the
   container ID.
3. Freeze: `cgroup.freeze = 1`, confirmed through `cgroup.events` within 2 s,
   otherwise quarantine.
4. Enumerate every subtree node's `cgroup.procs` and `cgroup.threads`,
   cross-checked against a pid-namespace enumeration (L5); for each non-init
   PID, `pidfd_open`, check that its `/proc/<pid>/cgroup` is inside the
   pinned subtree identified by the cgroup inode recorded at `STARTED`, with
   pid-namespace ancestry matching the container (M2), bracketed by liveness
   checks, then
   `pidfd_send_signal(SIGKILL)`. Mismatch or failed read: no signal,
   quarantine.
5. Wait on each killed pidfd (bounded), then re-verify while frozen that only
   init remains, with init's Uid, `CapEff 0` and `NoNewPrivs 1`; at most
   three rounds; no process with container UID 0.
6. Persist `QUIESCED` with the evidence.
7. Thaw (optionally first lowering `pids.max` to the helper's need and
   watching `pids.events`).
8. `podman exec -i --user 65531:65531 --workdir / … synai-workspace export`;
   checkpoints at READY, END and exit detect, but do not prove, the absence
   of other processes (any 65532 or unknown UID quarantines and discards the
   artifact). The container is not stopped before `EXPORTED`.
9. Host validation of every frame, `changed_files` against the staged
   manifest, artifact fsync, `EXPORTED`; then exact termination and removal
   by the recorded container ID, `TERMINATED`, `REMOVED`.

Option B2 (export with the cgroup still frozen, through a single-threaded
`setns` child) is the recorded stronger fallback (OQ-9).

**Registry states.** `broker_containers.lifecycle_state` is free text, so no
value migration is needed; new columns hold init identity, quiescence
evidence and export evidence. Every transition uses an explicit table and
compare-and-set (`UPDATE … WHERE lifecycle_state = :expected`, rowcount == 1)
(M3). Stored values are lowercase literals in the existing registry style:
`allocating` (shown as RESERVED), `created`, `started`, `import_verified`,
`running`, `quiescing`, `quiesced`, `exported`, `terminated`, `removed`,
`quarantined`. The uppercase names below are display labels only. The
existing `owned` stays for the legacy bind path, is unused in tmpfs mode and
is non-terminal for restart quarantine. Only `removed` is terminal.

| State (written before the side effect it guards) | Allowed next | On Broker restart |
| --- | --- | --- |
| `allocating` (reserved) | `CREATED`, `QUARANTINED` | Quarantine and contain; interrupted |
| `CREATED` | `STARTED`, `QUARANTINED` | Quarantine and contain; interrupted |
| `STARTED` | `IMPORT_VERIFIED`, `QUARANTINED` | Quarantine and contain; interrupted |
| `IMPORT_VERIFIED` | `RUNNING`, `QUARANTINED` | Quarantine and contain; interrupted; never re-imported |
| `RUNNING` (only state admitting untrusted task execs; trusted execs per step 1) | `QUIESCING`, `QUARANTINED` | Quarantine and contain; interrupted; tmpfs lost |
| `QUIESCING` | `QUIESCED`, `QUARANTINED` | Quarantine and contain; interrupted; no export |
| `QUIESCED` | `EXPORTED`, `QUARANTINED` | Quarantine and contain; interrupted; export never resumed |
| `EXPORTED` | `TERMINATED`, `QUARANTINED` | Quarantine and contain; interrupted; the artifact is forensic evidence only and **never released** (M4) |
| `TERMINATED`, `REMOVED` | Existing behaviour | Existing behaviour |
| `QUARANTINED` | Kept until Package D proof | Kept |
| `owned` (legacy bind path; unused in tmpfs mode) | Existing behaviour | Quarantine and contain |

At restart every value from `allocating` to `exported`, and `owned`, is
quarantined regardless of task state; `terminated` keeps its existing
handling (not quarantined at restart; existing reconciliation and Package D),
`quarantined` stays quarantined, and `removed` is terminal.
`synai/broker/registry.py:493-497` currently covers only `owned` and
`allocating` with an uncertain task. The allowed-state sets in the registry,
the containment-record validation and the registry owner are extended to
match. Releasing an `EXPORTED` artifact after a crash would need a separate,
Core-durable reconciliation design (trust-boundary invariant 11). An artifact
from a `terminated` container whose task is not `completed` is never
released, matching the current `collect` refusal
(`artifact_termination_unverified`, `synai/broker/app.py:1636-1650`).

**Cancel and terminate.** `_require_operation_custody`
(`synai/broker/registry.py:1098-1108`) exempts `cancel` and `terminate`;
they are refused with `worker_custody_unresolved` while another operation is
unresolved (`synai/broker/app.py:1704-1711`). During `quiescing`,
`quiesced` or `exported` the in-flight `complete` is unresolved, so both are
refused; any later one leads only to containment and quarantine, never to
resumed execution.

**Errors and refusals.**

- *Kept:* a refusal at least as strong as `bind_source_resolution_unaccepted`
  at the same call sites (`create_task`, `synai/broker/runtime.py:252-256`;
  `_require_accepted_execution_source`, `runtime.py:892-901`, reached from
  `start_owned` and `execute`) (M5); `runtime_storage_acceptance_pending`
  (`runtime.py:927-933`, and in readiness);
  `external_filesystem_resolution_unaccepted`;
  `sqlite_file_quota_vfs_unaccepted`.
- *New and unconditional:* `tmpfs_workspace_acceptance_pending` at every tmpfs
  create, import, exec, quiesce and export entry point and in readiness.
- *New (M6):* every structured file operation in tmpfs mode is refused with a
  dedicated code such as `tmpfs_file_operations_unsupported`.
- *New codes:* `container_uidmap_invalid`,
  `container_process_identity_invalid`, `task_quiescing`,
  `quiescence_freeze_timeout`, `quiescence_unverified`,
  `quiescence_cgroup_invalid`, `quiescence_init_lost`,
  `workspace_import_invalid`, `workspace_import_digest_mismatch`,
  `workspace_export_frame_invalid`, `workspace_export_limit`,
  `export_entry_{symlink,type,hardlink,sparse,owner,mode,xattr,changed,mount_crossing}`,
  `workspace_export_process_violation`, `dedicated_storage_unverified`,
  `dedicated_storage_capacity_low`.
- Removing `bind_source_resolution_unaccepted` from any active path is a
  separate owner-gated decision.

**Reuse and new modules.** Reused: `validate_snapshot`,
`validate_relative_path`, `_register_tree_path`, `stage_snapshot`, the
changed-files and artifact-manifest logic (refactored to take an entry
iterator), `ChildProcesses` (with bounded stdin), the supervision pidfd and
start-tick helpers, containment and removal, labels and inspect. New:
`synai/broker/workspace_frames.py` (codec and host validator),
`synai/broker/tmpfs_quiescence.py` (cgroup and pidfd),
`synai/broker/dedicated_storage.py` (statfs verifier), and the image files
(Containerfile, `synai-init`, `synai-workspace`; location to be chosen).

**Affected files:** `synai/broker/runtime.py`, `synai/broker/app.py`
(`start`, `complete`, `collect` and the file-operation gate),
`synai/broker/registry.py`, `synai/broker/registry_owner.py`,
`synai/broker/config.py`, `synai/broker/quota_slots.py`,
`synai/broker/snapshots.py`, the three new modules, the image files and new
tests.

**Adversarial tests** (by name):

- *Frame codec:* `test_frame_rejects_unknown_type`, `_length_over_max`,
  `_truncated_header`, `_truncated_payload`, `_bytes_after_end`,
  `_missing_end`, `_duplicate_end`, `_out_of_order_paths`, `_duplicate_path`,
  `_casefold_collision`, `_non_nfc_name`, `_invalid_utf8_name`,
  `_surrogate_name`, `_control_char_name`, `_dotdot_and_backslash`,
  `_absolute_path`, `_depth_over_16`, `_path_over_512`, `_file_over_1mib`,
  `_total_over_64mib`, `_501_files`, `_501_directories`, `_1003_inodes`,
  `_sha_mismatch`, `_size_mismatch`, `_file_as_parent`,
  `_end_count_mismatch`, `_listing_digest_mismatch`.
- *Envelope and helper process:* `test_envelope_over_8mib_refused_not_truncated`,
  `test_stdout_budget_kills_helper`, `test_stderr_bounded`,
  `test_helper_nonzero_exit_rejects`, `test_helper_deadline_kills`,
  `test_frame_decoder_seeded_fuzz_bounded`.
- *Helper export walk:*
  `test_export_rejects_{symlink,fifo,socket,hardlink,sparse_file,mode_000,setuid_file,wrong_owner,wrong_group,xattr,acl,mount_crossing,identity_change_during_read,surrogate_name}`,
  and a FIFO opened non-blocking without hanging.
- *Import:*
  `test_import_rejects_{manifest_digest_mismatch,unlisted_file,missing_file,wrong_hash,nonempty_workspace}`,
  `test_import_readback_runs_as_helper_before_running`.
- *Quiescence:* `test_quiesce_pid_reuse_detected`, PID reuse by a process
  outside the cgroup is never signalled, an unexpected child cgroup
  quarantines, exhausted rounds quarantine, an exec in flight at `QUIESCING`
  blocks the freeze, a healthcheck that creates a process is rejected,
  `test_export_aborts_on_task_uid_process`,
  `test_exec_refused_after_quiescing_write_ahead`,
  `test_exec_admission_by_lifecycle_state`,
  `test_cancel_or_terminate_refused_during_quiescing_complete`.
- *Registry and recovery:* a compare-and-set stale write is rejected;
  `test_crash_at_each_lifecycle_state_contains_never_resumes`;
  `test_restart_quarantine_covers_each_lifecycle_literal`; restart
  quarantine with the task in `ready` or `interrupted`; an `EXPORTED`
  artifact is never released after a crash; a `terminated` container's
  artifact is never released unless the task is `completed`; registry ENOSPC during recovery
  fails closed.
- *Create policy:* `test_create_arguments_exact`,
  `test_create_arguments_never_keep_id_mount_volume`,
  `test_inspect_rejects_uidmap_including_broker_uid`,
  `test_inspect_rejects_ipc_private`, `test_inspect_rejects_swap_unpinned`,
  an overflow ID other than 65534 is refused.
- *Refusals and digest:* `test_tmpfs_workspace_acceptance_pending_always_raised`;
  the bind-source and storage refusals are still raised in tmpfs mode; file
  operations are refused in tmpfs mode;
  `test_policy_digest_changes_with_profile`.

**Independent review scope.** A human, or a model outside the authoring
family; a separate agent call does not count. Scope: rootless `--uidmap`
semantics for the pinned Podman; the kernel Assumptions (freezer and
SIGKILL, zombies in `cgroup.procs`, the pidfd liveness pattern, capabilities
through namespace ancestry); the helper and the Broker frame validator; the
create and inspect policy; the write-ahead crash points and compare-and-set
transitions; the dedicated-storage verifier. Deliverable: written findings
with file and line, and a verdict per ADR 0008 condition.

**Host evidence.**

- *Campaign 3:* the Broker account created; exactly one `B:S:65536` line in
  `/etc/subuid` and `/etc/subgid`, overlapping nothing, including LXD's
  effective idmap; `newuidmap`/`newgidmap` capabilities; controllers
  delegated under the Broker account's user manager; the storage of the
  [storage recommendation](#storage-recommendation), with statfs, mountinfo,
  UUID-to-device evidence and the root-run host-wide mount enumeration; the
  runroot tmpfs; the image digest and helper-hash labels; the pinned
  `podman --version` and matching `podman info` layout; no Podman API socket.
- *Campaign 4:* host `uid_map`/`gid_map` lines (`0 S 65534` for the
  container; `0 B 1` and `1 S 65536` for the pause process); per-process
  status values; overflow IDs 65534; setuid-sweep and nested-userns
  negatives from 65532; the exact mount set, read-only cgroupfs and network
  limited to `lo`; the cgroup values, with exhaustion of memory, PIDs, CPU
  and both tmpfs mounts by bytes and inodes; quiescence against a fork bomb,
  `setsid` daemons, an mmap writer, an inotify watcher and planted FIFO,
  socket, symlink, hard-link, sparse and ACL entries; an import round trip
  with zero changes; a 1 MiB output flood; verified removal; Core sentinel
  hashes unchanged.

### Package B: physical worker custody

- **Reuse:** the existing crash-surviving supervisor and supervision flock;
  the protected registry owner. No second ownership ledger.
- **Missing:** an owner-side termination verifier (cgroup `populated=0`,
  pidfd and exit, and two agreeing `/proc` scans with proof of
  hidepid/ProtectProc and namespace visibility, after the uid-map fix);
  Broker instance exclusivity via the Broker service cgroup.
- **Rule:** an expired lease, a missing handle, a successful kill request or a
  free slot is never termination proof.
- **Addresses:** Broker review item 2.3 (flock does not cover `setsid` or
  fd-closing descendants).
- **Host evidence:** campaign 5.

### Package C: protected reconciliation history

The current registry seal is a SHA-256 stored in the same directory
(`synai/broker/registry.py:200-235`), so it is not an anchor.

- **Reuse:** the protected registry and authority design.
- **Minimum:** a cross-domain head (monotonic sequence and chain hash) held by
  the registry owner under a separate UID and signed by the owner; a
  Core-supplied nonce; Core persists the last-seen head, so deletion or
  substitution of the complete history is detected.
- **Trust assumption:** if implemented without a separate UID, ADR 0008 must
  state that it does not protect against a compromised Broker UID.
- **Addresses:** Broker review items 3.1 and 3.2.
- **Host evidence:** campaign 7, with package D.

### Package D: exact-allocation recovery

- **Reuse:** the registry, the quarantine, the package B verifier.
- **Missing:** cidfile-bound container identity; removal tombstones;
  owner-proofed absence (`exists==false` from the Broker UID alone is not
  proof); slot reuse only after verified removal, otherwise quarantine is
  kept.
- **Addresses:** Broker review item 2.1 (inspect→stop/rm TOCTOU).
- **Host evidence:** campaign 7.

### Recommended implementation order

Offline only; each step needs its own authorization, and none removes a
refusal:

1. Package A.
2. The Package 0 frame codec and parser (`workspace_frames.py`).
3. The create and inspect policy.
4. Registry states with compare-and-set transitions and recovery.
5. Quiescence against a fake cgroup tree (`tmpfs_quiescence.py`).
6. The dedicated-storage verifier (`dedicated_storage.py`).

## Storage recommendation

Design of record, 2026-12-03 at `d510af6`; **nothing is provisioned**, as
the owner directed. The owner prefers a dedicated fixed-size filesystem for
Broker-side storage if the inventory and reviewed design establish that it
meets the isolation, capacity, inode and accounting requirements
([decision record](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03)).

**Recommendation, conditional on campaign 1 facts** (no existing filesystem
mounted with `prjquota`, and spare capacity): dedicated fixed-size
filesystems, observed unprivileged with `fstatfs` instead of the root quota
inspector.

- **FS-1:** graph root and image scratch, `nodev,nosuid` (`noexec` is
  untested for overlay lower layers and is not set before campaign 4).
- **FS-2:** Broker logs, process temporary space and snapshot staging,
  `nodev,nosuid,noexec`.
- **Registry, seal and artifacts:** their own filesystem or a hard reserve,
  so that a log or temp flood cannot exhaust registry or recovery writes;
  registry ENOSPC during recovery fails closed (ADR condition 11). The
  registry owner later gets its own filesystem (Package C, OQ-10).
- **Runroot:** a bounded tmpfs (`size`, `nr_inodes`, mode 0700, owned by the
  Broker account).

Exclusivity is not proven by same-namespace mountinfo. It requires a mount
root owned by the Broker account with mode 0700 and a trusted root, a
root-run host-wide mount enumeration in campaign 3, and an operator
attestation. Dedicated filesystems bound aggregates, not individual roles
that share one. If campaign 1 shows an existing qualified `prjquota`
filesystem, the quota path keeps per-role bounds but still needs the root
inspector accepted; OQ-11 in ADR 0008 asks whether a file owner can change
the project ID, which would mean `prjquota` does not bound a writer running
as the Broker account.

**Writable domains** (from code at `d510af6` unless marked):

| Domain | Writer | Bound (bytes / inodes) | Accounting evidence |
| --- | --- | --- | --- |
| Graph root: layers, container upper/work, libpod DB (`podman_graph`) | Podman, crun, conmon as the Broker account | 4 GiB / 131,072 role cap | `fstatfs` or quota; size for an ID-shifted layer copy under the non-default mapping (Assumption, OQ-6) |
| Runroot, engine temp, `XDG_RUNTIME_DIR` (`podman_runtime`) | Same | 512 MiB / 16,384 | Bounded tmpfs; mountinfo options and statfs |
| Container logs | None (`--log-driver none`); conmon diagnostics go to journald | Host journald (outside the Broker) | `SystemMaxUse` (not collected) |
| Image import scratch (`image_scratch`) | Podman (campaign 3 load only) | 512 MiB / 16,384 | statfs or quota |
| Snapshot staging | Broker | 144 MiB allocated / 2,006 inodes per task | Aggregate statfs; per-task bound only with `max_active_tasks = 1` and capacity checks on quarantined leftovers |
| Registry, seal, artifacts, Podman home, supervisor journal (`broker_state`) | Broker; later the registry owner | 512 MiB / 16,384; journal ≤ 8 MiB | statfs or quota; own filesystem or hard reserve |
| Broker logs, temporary, cache (`broker_logs`, `temporary`) | Broker | 512 MiB each | statfs or quota |
| `/workspace` and `/tmp` tmpfs | Task; helper at import | 128 MiB / 4,096 and 64 MiB / 4,096, charged to the memory cgroup | Host `/proc/<init>/mountinfo`; `memory.stat shmem`; ENOSPC tests |
| SysV shm, POSIX mqueue | Task (private IPC namespace, no `/dev/shm` or mqueue mount) | Memory cgroup; `--ulimit msgqueue=0` | `memory.stat` |
| SysV message queues | Task | To be established: `RLIMIT_MSGQUEUE` covers POSIX queues only, so the IPC-namespace `msgmni`/`msgmnb` limits apply (Assumption) | Host facts, not collected |
| Core dumps | Kernel, on a task crash | `--ulimit core=0`; a `core_pattern` pipe handler runs on the host and needs its own bound (Assumption) | `core_pattern` (not collected) |
| Core snapshots | Core | Core app-level accounting; physical bound outside Package 0 | Core's own domain |

**Minimal code change.** `StorageRole.bounding` (`"project_quota"` or
`"dedicated_filesystem"`), with `project_id` optional and required only for
`project_quota` (today `StorageRole.validate`,
`synai/broker/config.py:124-149`, requires it); a `bounding` column in
`broker_storage_roles`; the new `synai/broker/dedicated_storage.py` statfs
verifier (pinned no-follow `mount_path`, `fstatfs` type and capacity, mount
ID and mountinfo entry, options, `/dev/disk/by-uuid` device match, root owner
and mode); and `bounding` branches in `synai/broker/quota_slots.py` and
`synai/broker/app.py`. `runtime_storage_acceptance_pending` stays.

**Deciding host facts.** Collected by the inventory: `df -hT` and `-iT`,
`findmnt` options (`prjquota`), `lsblk` spare devices,
`RuntimeDirectorySize`, `storage.conf` and the kernel version. **Not
collected:** LVM free space and ext4 feature flags (both need root),
`RuntimeDirectoryInodesMax`, `mounts.conf`, `core_pattern` and the SysV IPC
limits.

## Read-only host inventory

`scripts/single_host_inventory.sh` (sha256
`bd9b0ce88061f5f72a459b8788af9348ecb78d7bf32c8b2e732bb1e345c62ebb` when
written) is a POSIX `sh`, unprivileged script with 10 sections: identity,
kernel, cgroup v2, memory/Ollama, identities/subids, `/proc`, LSM, runtime
installation, storage, LXD presence. It uses no `sudo`, does not invoke
`podman`, `lxc`/`lxd` or `snap`, uses no D-Bus-activated tools (its only
D-Bus use is read-only `systemctl show`); the script itself writes no files;
the local Ollama server may log the GET requests and `getent` may consult
configured name services. Each probe is bounded to 10 s, then killed 2 s
later, when `timeout` is
available; a run that does not end with `### INVENTORY COMPLETE` is
incomplete and must not be retained as evidence. Its command set is guarded by
`tests/test_single_host_inventory.py`. For this path it is the retained,
hashable alternative to the ad hoc command list in the
[single-host path](single-host-phase-13.md#operator-actions-and-authorization-order);
unlike that list, it defers `podman --version`.

**How to run and retain.** The exact procedure is in the script header:
`umask 077`; an evidence directory `$HOME/synai-evidence/inventory-<UTC>`;
record the commit and the script sha256; keep stdout, stderr and the exit
status. Keep the raw output private; share only a reviewed, redacted summary.
The output is a point-in-time observation, not acceptance evidence.

**Deferred by design, each needing separate approval:**

- `podman --version` and `podman info`, which can initialise storage or
  runtime state;
- root-only probes (AppArmor profile list, quota usage).

**Known limitation:** `conmon` and `netavark` in `/usr/libexec/podman` are
not on `PATH`; package queries still show whether they are installed.

**LXD and P1A.** The single-host path leaves LXD untouched; the inventory only
observes its presence (`command -v`, `readlink /snap/lxd/current`).
`/etc/subuid` may show LXD idmap overlaps, which the inventory records. P1A
belongs to the strict A.5 LXD-removal campaign
([A.5 record](../../security/phase-13f-a5-acceptance.md#campaign-1-incident-progress-2026-10-17))
and is not needed for this unprivileged inventory. It becomes necessary only
if a proposed operation would touch LXD, snap, host networking or the
security configuration. The historical P1A command set is not retained in the
repository and must not be reconstructed.

## Campaign 1 status

**Awaiting operator evidence; not reviewed; no host capability is
confirmed** (2026-12-03, `d510af6`). No inventory output or summary exists in
the checkout. The script sha256 is unchanged at
`bd9b0ce88061f5f72a459b8788af9348ecb78d7bf32c8b2e732bb1e345c62ebb`: QA
recomputed it on 2026-12-03 before commit `8fcee64` with
`sha256sum scripts/single_host_inventory.sh`, and the output matched.

**How the owner provides it:** either exact file paths that the owner
explicitly authorizes for reading, or a reviewed, redacted summary committed
in the checkout.

**Review checklist.** An absent, unreadable or timed-out observation is not
a successful check.

- Commit and script identity; exit status and the `### INVENTORY COMPLETE`
  marker; the outcome of every probe.
- Kernel and OS.
- cgroup v2 controllers and delegation. The `CONFIG_CGROUP_FREEZER` probe
  (`scripts/single_host_inventory.sh:144`) applies to cgroup v1 only and
  says nothing about the cgroup v2 freezer.
- User namespaces and subordinate IDs.
- AppArmor and other LSMs.
- Container runtime installation.
- Memory and the Ollama reserve.
- Filesystems and capacity.
- Storage and identity conflicts.

**Known inventory blind spots,** to be covered by a later read-only addendum
or a later campaign:

- the Broker service account's own cgroup delegation (the inventory runs as
  the operator);
- LXD's effective idmap;
- `kernel.overflowuid` and `kernel.overflowgid`;
- `core_pattern`;
- `shm_rmid_forced`;
- ext4 feature flags and LVM free space (both need root);
- `mounts.conf`;
- `RuntimeDirectoryInodesMax`;
- the seccomp profile content (only its hash is collected).

## Qualification campaigns

Each campaign is separately approved. **None has been executed.** Host
commands for campaigns 3–8 are to be prepared after inventory review; none is
specified here. Approval of one campaign never implies the next. Every
campaign retains its evidence privately with the commit and script or image
digests, and a campaign that cannot show a required property stops rather
than falling back to host execution or LXD.

| # | Campaign | Prerequisites | Purpose and required evidence | Pass / fail | Operator approval boundary | Host modifications | Cleanup / rollback |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Read-only inventory | None | Fresh host facts for design review | Pass: exit 0 with the marker; output retained with commit and sha256. Fail: otherwise | Running the script unprivileged; nothing deferred above | None, apart from the evidence directory in the operator's home | Delete the evidence directory if wanted |
| 2 | Reviewed runtime workspace and ownership design | Campaign 1; packages 0 and A at design freeze | ADR 0008 accepted by the owner, with an independent review | Pass: recorded owner decision and independent review. Fail: either absent | Owner decision only | None | Not applicable |
| 3 | Disposable runtime preparation | Campaign 2 | Broker service identity; subuid/subgid ranges that do not overlap LXD; image built with the helper; storage-role bounding (owner choice, see below) | Pass: each item created as approved and verified against the inventory. Fail: any overlap or unverifiable item | Each mutation approved individually, naming host, identity, paths, image digest, exact command, bounds and rollback | Yes; exact list from the inventory | Remove the created identity, storage and image; restore only newly created, verified-owned resources |
| 4 | Isolation and resource-limit testing | Campaign 3; package 0 | uid_map excludes the Broker UID; no network; mount set; memory/swap/PIDs/CPU; tmpfs size and inode limits; output bounds; no Core state or sockets visible | Fail: any limit not enforced or any mapping wrong | Container execution in the disposable environment | Disposable containers only | Verified removal of every created container and tmpfs |
| 5 | Worker termination and restart recovery | Campaign 4; package B | Kill and restart of supervisor and Broker; termination proof per package B | Fail: any reuse or success without proof | Same, plus process kills of owned processes only | None beyond campaign 4 | As campaign 4 |
| 6 | Real-host mTLS handshake and certificate verification | Campaign 3; package A | Real handshake, including a negative wrong-pin peer sending zero request bytes | Fail: any byte sent to a wrong-pin peer | Test PKI provisioning on the host | Test certificates and keys | Remove the test PKI |
| 7 | Exact-allocation removal and reconciliation | Campaigns 4–6; packages C and D | Stranded allocation, lost response, reused slot | Fail: slot reused or quarantine released without proof | Container execution and removal of owned allocations only | Disposable containers only | Verified removal; quarantine kept where unproven |
| 8 | First disposable end-to-end coding task | Campaigns 1–7 | One disposable project, one operator, one task, explicit plan approval, local Ollama, no network; verified cleanup; a provenance-bearing result; no patch applied to original files | Fail: any single-host acceptance test violated. **Pass is still not production acceptance** | Explicit approval of the exact task and environment | Disposable project and allocation | Verified cleanup of all task resources |

The measurable conditions for campaigns 4–8 are the
[single-host acceptance tests](single-host-phase-13.md#single-host-acceptance-tests).

Campaign 2 status, 2026-12-03: the owner decision is recorded as a
conditional engineering direction, not acceptance, and no independent review
exists, so campaign 2 has **not** passed.

## Operator decisions

Recorded 2026-12-03 (owner's words in the
[ADR 0008 decision record](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md#decision-record-2026-12-03)):

- The single-host path is adopted as the product development target.
- ADR 0008 is approved as a conditional engineering direction; it is not
  security-accepted or production-authorized.
- A dedicated fixed-size filesystem is preferred for Broker-side storage,
  subject to the inventory and reviewed design; not to be provisioned yet.
- Deferred: Podman runtime probes (including `podman --version` and
  `podman info`), host modifications, LXD operations and unrelated
  repository maintenance (including `LICENSE`/`NOTICE` and the tracked
  `web/node_modules/`, open issues in
  [project status](../../overview/project-status.md#known-repository-issues)).

Still open:

1. The storage mechanism, after campaign 1 is reviewed.
2. D-2: `noexec` on `/workspace` for python-small.
3. Removal of `bind_source_resolution_unaccepted` from any active path (a
   separate owner-gated decision; not part of Package 0).
4. The Package A decisions: both reconcile refusals, the refusal code name,
   single-pin rotation, and acknowledging h11 as a direct dependency.

*Superseded list (2026-12-03, before the owner decision):* "1. Adopt, or
decline, the single-host path and ADR 0008. 2. Choose the storage-role
bounding mechanism: ext4 `prjquota` with the native inspector, or a dedicated
fixed-size filesystem. The latter needs a new `StorageRole` kind, because
`StorageRole.validate` (`synai/broker/config.py:124-149`) requires a
`project_id`. 3. Approve, or not, `podman --version` and `podman info`
(possible storage write). 4. Dispositions of `LICENSE`/`NOTICE` and the
tracked `web/node_modules/`." Item 1 is decided; item 2 is narrowed to an
owner preference, and the design now adds a `bounding` field rather than a
new kind; items 3 and 4 are deferred.

**Next owner action:** supply the campaign 1 inventory evidence as described
in [Campaign 1 status](#campaign-1-status), and settle the Package A
decisions before its implementation is authorized.

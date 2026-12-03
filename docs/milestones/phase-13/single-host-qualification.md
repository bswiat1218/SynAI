# Phase 13: single-host qualification plan

**Status: plan; nothing in it is executed, accepted or authorized.** Written
2026-12-03 at `8aa8e1d`. It breaks the proposed
[single-host path](single-host-phase-13.md) into engineering packages and
host qualification campaigns. It is not an acceptance record, does not amend
the [A.5 matrix](../../security/phase-13f-a5-acceptance.md), and does not
authorize any host change. Production Broker and Agent Task execution remain
**NO-GO**. Current state: [project status](../../overview/project-status.md).
Evidence: the
[2026-12-03 verification entry](../../history/verification/phase-13-verification.md#ci-at-8aa8e1d-f1-custody-fix-and-single-host-planning--2026-12-03).

The runtime design these packages implement is the **proposed**
[ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md).
Its 10 mandatory conditions are not repeated here.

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

### Package 0: tmpfs workspace runtime adapter

Implements ADR 0008 conditions 2–6 and folds in the latent create-policy
findings in `create_arguments` (`synai/broker/runtime.py:260-283`).

- **Reuse:** `RootlessPodmanRuntime`, snapshot staging and manifest digests,
  the registry state machine, the artifact envelope.
- **Missing:** the create-argument changes (ADR conditions 2–5); the reaping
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
- **Review:** includes the independent export-parser review (ADR condition 6).
- **Host evidence:** campaigns 3 and 4.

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

## Operator decisions

1. Adopt, or decline, the single-host path and
   [ADR 0008](../../architecture/adr/0008-single-host-tmpfs-task-workspace.md).
2. Choose the storage-role bounding mechanism: ext4 `prjquota` with the native
   inspector, or a dedicated fixed-size filesystem. The latter needs a new
   `StorageRole` kind, because `StorageRole.validate`
   (`synai/broker/config.py:124-149`) requires a
   `project_id`.
3. Approve, or not, `podman --version` and `podman info` (possible storage
   write).
4. Dispositions of `LICENSE`/`NOTICE` and the tracked `web/node_modules/`,
   which are open repository issues in
   [project status](../../overview/project-status.md#known-repository-issues).

**Next owner action:** review and decide on the proposed ADR 0008 and the
single-host path, and run `scripts/single_host_inventory.sh` on the server
with the evidence retention above.

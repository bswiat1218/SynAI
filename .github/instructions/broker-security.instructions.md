---
name: SynAI Broker and native security boundaries
description: Additional constraints for quota, registry, VFS, sandbox, supervisor and phase-security work.
applyTo: 'synai/broker/**,prototypes/**,tests/test_broker*.py,tests/test_quota_inspector_prototype.py,docs/security/**'
---
# Broker / native / filesystem security

- Read `docs/milestones/phase-13/phase-13f-a-sandbox-broker.md` and `docs/security/phase-13f-a5-acceptance.md` before making security or acceptance claims. Preserve the latter document's **existing 13-row matrix** as the authoritative A.5 acceptance ledger. `docs/security/README.md` indexes the security records and states which one is authoritative for what.
- Keep status distinctions explicit: implemented vs deterministically tested vs independently observed real-kernel/runtime evidence vs production-accepted.
- For descriptor- and identity-sensitive operations, address concurrent replacement, symlink/hardlink substitution, file descriptor retention, filesystem/mount/project/namespace identity, same-UID adversaries and cancellation/late completion.
- Native quota access remains read-only unless an exact VM campaign manifest authorizes a separately scoped operation. Never infer quota enforcement from counters, configuration or fixtures alone.
- SQLite VFS under shared UID does not establish authority against hostile same-UID actors. Preserve registry-owner separation and the production adapter refusal until its identity/custody/durability/IPC boundaries have been independently accepted.
- Only exact owned processes/containers may be terminated or reconciled. Neither a signal nor a timeout proves physical completion/reaping. Preserve evidence and quarantine uncertain ownership.
- Workspace import/export must not grant the untrusted task write access to the original client project. Treat Podman paths/inspect output as claims requiring independent source and runtime identity verification.
- Maintain existing fail-closed launch/readiness checks, documented storage limits and approval gates. Add targeted negative and crash/recovery tests when changing those paths.
- A design review or a read-only reviewer is not a substitute for executed code tests or independently collected runtime evidence.

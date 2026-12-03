# SynAI documentation

This is the navigation entry point for SynAI 2.0 documentation. Documents are
organized by purpose. You should not need to know a phase filename to find the
right page.

## Start here

| If you want to… | Read |
| --- | --- |
| Understand what SynAI is | [Project overview](overview/project-overview.md) |
| Know what works today and what is blocked | [Project status](overview/project-status.md) |
| See past, current and future milestones | [Roadmap](overview/roadmap.md) |
| Decode a term or a status label | [Terminology](overview/terminology.md) |
| Understand how the system fits together | [System overview](architecture/system-overview.md) |
| Set up a development environment | [Getting started](development/getting-started.md) |
| Check a security or acceptance requirement | [Security records](security/README.md) |

## Overview

- [Project overview](overview/project-overview.md): purpose, components and scope.
- [Project status](overview/project-status.md): the single current-state summary.
- [Roadmap](overview/roadmap.md): Phases 0–13, the current milestone and what a usable autonomous coding workflow still needs.
- [Terminology](overview/terminology.md): glossary and status vocabulary.

## Architecture

- [System overview](architecture/system-overview.md): current components, wiring, data and communication flows.
- [Trust boundaries](architecture/trust-boundaries.md): mandatory invariants and the authority matrix. Normative.
- [Protocol contracts](architecture/protocols.md): browser, device, snapshot and Core–Broker wire contracts.
- [Architecture baseline](architecture/synai-2.0.md): the Phase 13F-A entry baseline (2026-10-10), including goals, non-goals, identity model and the 13B–13E alignment assessment.
- [Phase compatibility](architecture/phase-compatibility.md): how Phase 0–13E components map onto the distributed design.
- Components:
  - [Coding-agent backend](architecture/components/coding-agent-backend.md): repository intelligence, context, planning, runtime, verification, repair, review, Git/checkpoints, autonomy policy, model routing and project memory (Phases 0–12).
  - [Index/context worker](architecture/components/index-context-worker.md): the supervised snapshot intelligence subprocess.
- Decisions (durable records):
  - [ADR 0001](architecture/adr/0001-control-plane-execution-separation.md): separate control plane from execution.
  - [ADR 0002](architecture/adr/0002-client-agent-local-authorization.md): Client Agent authorization and local consent.
  - [ADR 0003](architecture/adr/0003-core-immutable-snapshot-store.md): snapshots through Core's immutable store.
  - [ADR 0004](architecture/adr/0004-rootless-podman-broker.md): rootless Podman Sandbox Broker.
  - [ADR 0005](architecture/adr/0005-logical-project-vs-filesystem-identity.md): logical project versus filesystem identity.
  - [ADR 0006](architecture/adr/0006-browser-chat-agent-task-separation.md): Browser Chat is separate from Agent Tasks.
  - [ADR 0007](architecture/adr/0007-data-and-memory-compatibility.md): historical data and memory compatibility.
  - [ADR 0008](architecture/adr/0008-single-host-tmpfs-task-workspace.md): single-host tmpfs task workspace. **Proposed; owner decision required; not accepted.**

## Development

- [Getting started](development/getting-started.md): interpreter requirements, install and frontend setup.
- [Testing](development/testing.md): test commands, opt-in gates, CI jobs and known environment constraints.
- [Contributing and documentation maintenance](development/contributing.md): change workflow and the rules that keep these documents accurate.
- [Copilot development agents](development/copilot-setup.md): the Orchestrator and specialist development agents, skills, permissions, quick start and manual acceptance checks.
- [Agent run state](development/agent-run-state.md): the goal-loop working checkpoint. Working state only; not project status and not an acceptance record.

## Operations

- [Deployment and running services](operations/deployment.md): what can be run today, supported topology, limits and recovery pointers.
- [Configuration reference](operations/configuration.md): environment variables for Core, Client Agent and Broker.
- [Client Agent guide](milestones/phase-13/phase-13e-client-agent.md): install, pair, authorize a workspace and upload a snapshot.

## Security and acceptance

- [Security records index](security/README.md): which record is authoritative for which requirement.
- [Phase 13F-A.5 acceptance](security/phase-13f-a5-acceptance.md): the authoritative 13-row acceptance matrix.
- [Task workspace architecture decision](security/phase-13f-a5-workspace-architecture-decision.md): the Option B isolated workspace design.
- [Phase 13F-A.2 host qualification package](security/phase-13f-a2-qualification.md): historical host findings and provisioning procedure.

## Experimental prototypes

Native code under `prototypes/`, documented in place. None is loaded by a
SynAI service or counts as kernel or production evidence.

- Quota inspector crates: [`quota-inspector`](../prototypes/quota-inspector/README.md), [`quota-inspector-abi`](../prototypes/quota-inspector-abi/README.md), [`quota-inspector-native`](../prototypes/quota-inspector-native/README.md), [`quota-inspector-protocol`](../prototypes/quota-inspector-protocol/README.md).
- [`sqlite-dirfd-vfs`](../prototypes/sqlite-dirfd-vfs/README.md): descriptor-relative SQLite VFS.

## Milestones

- [Milestone index](milestones/README.md): every phase record, its status and a reading guide to Phase 13.
- [Single-host completion path](milestones/phase-13/single-host-phase-13.md): the proposed working path for the personal single-host target. It does not replace the A.5 acceptance requirements.
- [Single-host qualification plan](milestones/phase-13/single-host-qualification.md): engineering packages, the read-only host inventory, qualification campaigns and operator decisions for that path. A plan, not an acceptance record.

## History

- [History index](history/README.md): verification records, archived checkpoints and the table of relocated documents.
- [Phase 13 verification record](history/verification/phase-13-verification.md): executed commands, results, failures and review findings, newest first.

## Which document is authoritative

| Question | Authority |
| --- | --- |
| What may each component do? | [Trust boundaries](architecture/trust-boundaries.md) |
| Has an A.5 security requirement been accepted? | [A.5 acceptance matrix](security/phase-13f-a5-acceptance.md) |
| What exactly was tested, and with what result? | [Verification record](history/verification/phase-13-verification.md) |
| What does a milestone require and deliver? | Its record under [milestones](milestones/README.md) |
| What is the current state, in brief? | [Project status](overview/project-status.md), a summary that links to the above and never overrides them |
| What does the code do? | The source and its tests |

When a summary and an authoritative record disagree, the record wins and the
summary must be corrected.

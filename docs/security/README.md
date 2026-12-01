# Security and acceptance records

This directory holds the security requirements and acceptance evidence for
SynAI. File paths here are kept stable because agents, instructions and other
records cite them.

## What is authoritative for what

| Record | Authority | Current standing |
| --- | --- | --- |
| [Trust boundaries](../architecture/trust-boundaries.md) | The mandatory invariants and the authority of each component | Normative |
| [Phase 13F-A.5 acceptance](phase-13f-a5-acceptance.md) | **The only acceptance ledger for the A.5 requirements**: its 13-row [matrix](phase-13f-a5-acceptance.md#matrix) | No row is production accepted. Every live column still requires real evidence or external approval |
| [Task workspace architecture decision](phase-13f-a5-workspace-architecture-decision.md) | The Option B isolated task workspace design and its GO/NO-GO gates | Design approved for offline work only; a conditional target |
| [Phase 13F-A.2 qualification package](phase-13f-a2-qualification.md) | Host findings, storage design and the unexecuted provisioning procedure from 2026-10 | Historical. Recorded as not ready; never independently reviewed. Host facts in it are not fresh |
| [Phase 13F-A.1 acceptance matrix](../milestones/phase-13/phase-13f-a-sandbox-broker.md#phase-13f-a1-acceptance-matrix) | Broker invariants at 13F-A.1 | Unit rows pass; runtime rows blocked |
| [Verification record](../history/verification/phase-13-verification.md) | What was executed, with what result, and what reviewers found | Evidence log, newest first. Not an acceptance ledger |

## Rules

- **Do not create a second acceptance matrix.** Summaries elsewhere link to
  these records.
- **A gate passes only with supporting evidence** of the class it requires.
  Offline, fixture, fake-runtime and Broker-double results never satisfy a
  live-evidence or production column.
- **A design review or a read-only reviewer is not executed evidence**, and a
  separate agent call does not by itself establish an independent review.
- **Preserve negative results**: failed runs, declined proposals, unaccepted
  qualification work and unresolved risks stay in the record.
- **Readiness refusals stay in place** until the boundary they guard has been
  independently accepted.

## Two targets, one ledger

Phase 13 has the original strict A.5 qualification target, which remains in
force for the existing Broker implementation, and a narrower
[single-host completion path](../milestones/phase-13/single-host-phase-13.md),
which is recorded as a proposed target with no retained owner decision
adopting it. The single-host path is a product-scope assessment. It does not amend, cancel
or reinterpret any A.5 requirement, and an alternative mechanism must earn
its own acceptance under review; it cannot inherit an A.5 pass or skip an
A.5 check. The roadmap explains the relationship:
[two Phase 13 targets](../overview/roadmap.md#two-phase-13-targets).

## What acceptance still requires

This page deliberately carries no requirement list of its own. For a short
summary of the outstanding work, read
[remaining qualification work](../overview/project-status.md#remaining-qualification-work);
for the requirements themselves, read the records in the table above.

## Agent guidance

Scoped rules for security-sensitive paths are in
[`.github/instructions/broker-security.instructions.md`](../../.github/instructions/broker-security.instructions.md).

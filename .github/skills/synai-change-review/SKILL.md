---
name: synai-change-review
description: Independent code review and security review of an actual SynAI change set. Use when reviewing a diff for correctness, regressions, scope, test adequacy, trust-boundary safety and supported acceptance claims.
---
# Change review (code and security)

## Required context

The objective, approved scope, the changed-file list and the verbatim `git
diff` (captured by an agent with terminal access if the reviewer has none).

## Procedure

1. Read each changed file in full, not only the hunks. Read affected callers and tests.
2. Check the diff against the approved scope; flag unrelated or unapproved changes.
3. Code review: correctness, regressions, interface compatibility, error handling, concurrency and state, unnecessary complexity, architectural deviation, missing or weakened tests, documentation updates.
4. Security review (security-sensitive changes): apply `docs/architecture/trust-boundaries.md` and, for Broker, native and filesystem paths, `.github/instructions/broker-security.instructions.md`. Look for weakened refusals, readiness checks and approval gates; fail-open paths; identity and race issues; input validation; data exposure; dependency risk.
5. Check that every acceptance or "verified" claim cites real executed evidence.

## Expected output

Findings by severity (Critical to Informational) with file:line, impact,
reasoning or reproduction, and fix; missing tests; what was reviewed; what
could not be verified.

## Escalate when

A Critical or High finding exists, the diff was unavailable, or verification
requires execution the reviewer cannot perform.

---
name: SynAI Python implementation and tests
description: Scoped conventions for Python services and unittest-based regression tests.
applyTo: 'synai/**/*.py,tests/**/*.py'
---
# Python change guidance

- Target Python 3.12.x only; use its features where consistent with adjacent source and keep the existing package boundaries.
- Prefer the existing `unittest` modules and fixtures; do not convert the test suite to a new framework without explicit scope.
- Prefer a verified Python 3.12 environment such as `.venv-3.12/bin/python`; check its version, SQLite extension-loading capability and dependencies before testing. Do not replace an existing environment without authorization.
- Run a targeted test for every changed behavior, then the verified interpreter's `-m unittest discover -s tests` when applicable. Record executed commands and outcomes rather than asserting that tests passed without execution.
- Broker fixtures may reject the default temporary directory because of untrusted ownership or permissions in its ancestry. Before choosing a temporary directory, validate the actual fixture path and every ancestor against `Directory._check_permissions()` and confirm the sandbox permits that scratch location. Never loosen Broker checks, change permissions, or bypass sandbox restrictions to fix fixture failures.
- Core storage fixtures must also remain outside the source checkout. If sandbox rules permit a trusted sibling scratch directory, run discovery from an isolated source copy instead of placing test storage beneath that copy. Otherwise report the environment blocker.
- In the 2026-11-27 sandbox run, `TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m unittest discover -s tests -p 'test_broker_safety_transitions.py' -v` passed 23 tests with no failures, errors or skips. Use this `TMPDIR` only while the repository directory and its ancestry remain trusted and current sandbox scratch rules permit it; revalidate rather than assuming the earlier result still applies. This fixture result is not live-runtime acceptance evidence.
- In task, snapshot, registry, authorization and broker code, explicitly test refusals, malformed inputs, cancellation, replay and crash/recovery whenever affected.
- Never expose an untrusted code-execution capability through Chat handlers or bypass explicit task approvals.

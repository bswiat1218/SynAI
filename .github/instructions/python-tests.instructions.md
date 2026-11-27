---
name: SynAI Python implementation and tests
description: Scoped conventions for Python services and unittest-based regression tests.
applyTo: 'synai/**/*.py,tests/**/*.py'
---
# Python change guidance

- Use Python 3.12+ features only where consistent with adjacent source; keep the existing package boundaries.
- Prefer the existing `unittest` modules and fixtures; do not convert the test suite to a new framework without explicit scope.
- Prefer `.venv/bin/python`; verify its version (Python 3.12+) and dependencies before testing, for example with `.venv/bin/python --version`, `.venv/bin/python -m pip check`, and imports of the dependencies declared in `pyproject.toml`.
- Run a targeted test for every changed behavior, then `.venv/bin/python -m unittest discover -s tests` when applicable. Record executed commands and outcomes rather than asserting that tests passed without execution.
- Broker fixtures may reject the default temporary directory because of untrusted ownership or permissions in its ancestry. Before choosing a temporary directory, validate the actual fixture path and every ancestor against `Directory._check_permissions()` and confirm the sandbox permits access. Never loosen Broker checks, change permissions, or bypass sandbox restrictions to fix fixture failures.
- In the 2026-11-27 sandbox run, `TMPDIR=/home/luser/synai PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m unittest discover -s tests -p 'test_broker_safety_transitions.py' -v` passed 23 tests with no failures, errors or skips. Use this `TMPDIR` only while the repository directory and its ancestry remain trusted and sandbox access is permitted; revalidate rather than assuming the earlier result still applies. This fixture result is not live-runtime acceptance evidence.
- In task, snapshot, registry, authorization and broker code, explicitly test refusals, malformed inputs, cancellation, replay and crash/recovery whenever affected.
- Never expose an untrusted code-execution capability through Chat handlers or bypass explicit task approvals.

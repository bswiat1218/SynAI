---
name: synai-failure-diagnosis
description: Root-cause analysis of failing SynAI tests, builds, CI jobs or runtime errors. Use when a check fails and the cause is not obvious, before attempting a fix.
---
# Failure diagnosis

## Procedure

1. Capture the exact failing command, interpreter and tool versions, and the full error.
2. Reproduce with the smallest command, such as a single test method: `PYTHONPATH=tests .venv-3.12/bin/python -m unittest tests.test_x.Class.test_y -v`.
3. Check common environment causes first: wrong interpreter, missing dependency, temporary-directory ownership checks (see `docs/development/testing.md`), sandbox denial, opt-in gate state, stale build artifacts.
4. Bisect the boundary: recent changes (`git log`, `git diff`), fixture vs production code, input data.
5. Confirm the hypothesis with evidence (a targeted assertion, log line or minimal reproduction) before naming a root cause.
6. Classify the failure as an implementation, test, environment, architecture or security defect.

## Expected output

The reproduction, root cause and evidence, classification, proposed minimal
fix, and the check that will confirm it.

## Escalate when

Reproduction needs unauthorized operations, or three hypotheses failed. In
that case report the evidence and remaining hypotheses.

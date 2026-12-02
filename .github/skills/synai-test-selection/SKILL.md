---
name: synai-test-selection
description: Select, run and report SynAI tests and deterministic checks for a change (Python unittest, frontend, native prototypes, documentation and agent configuration checks). Use before claiming any change is verified.
---
# Test selection and execution

## Required context

The changed files and the acceptance criteria. Commands, gates and CI jobs
are in `docs/development/testing.md`; scoped rules are in
`.github/instructions/python-tests.instructions.md`.

## Procedure

1. Map changed paths to checks:
   - `synai/**`, `tests/**`: the matching `tests/test_*.py` modules (area table in the testing guide), then full discovery when the change is broad.
   - `web/**`: `npm run typecheck`, `npm test`, `npm run build` in `web/`.
   - `prototypes/**`: the crate or VFS commands in its README.
   - Markdown under `docs/`, `.github/`, `prototypes/`, `README.md`: `python scripts/check_docs.py`.
   - `.github/agents/**`, `.github/skills/**`: `python scripts/check_agents.py`.
2. Use a verified Python 3.12 interpreter (`.venv-3.12/bin/python` when present; check `--version`). Run the focused test first:
   `PYTHONPATH=tests .venv-3.12/bin/python -m unittest tests.test_<module> -v`
3. Widen only when needed: `.venv-3.12/bin/python -m unittest discover -s tests`.
4. Leave opt-in gates (containers, live Ollama, VM) disabled unless the exact environment is authorized. A skip is not a pass.
5. On Broker temporary-directory failures, follow the testing guide; never loosen checks or permissions.

## Expected evidence

Exact commands, interpreter version, pass/fail/skip/error counts, and the
skipped gates with reasons.

## Escalate when

Failures look environmental (hand to the Debugger), a test would need
weakening to pass, or a gate needs authorization.

---
name: SynAI frontend conventions
description: Guidance for React TypeScript UI and its tests.
applyTo: 'web/**/*.ts,web/**/*.tsx,web/**/*.css'
---
# React / TypeScript

- Preserve SynAI's web-first, slate-dark-only UI, clear distinction between Chat and Agent Task, and existing accessibility expectations.
- Reuse the current React/TypeScript components, API schemas and test patterns; do not reintroduce the retired TUI.
- Prefer `npm run typecheck`, `npm test`, and `npm run build` in `web/` after applicable changes; run Playwright suites only with their documented setup and record skipped integration coverage.
- Do not invent enabled Broker/task execution routes in the frontend when the backend documents them as future work or security-gated.

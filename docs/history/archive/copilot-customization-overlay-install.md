# Install SynAI's VS Code Copilot customizations

> **Superseded on 2026-12-01.** Archived unchanged apart from this note and
> link targets. The current guide is
> [Copilot development agents](../../development/copilot-setup.md). The
> `SynAI Engineer` and `SynAI Security Reviewer` agents named below were
> consolidated into `SynAI Implementation` and `SynAI Security Auditor`.

> **Note.** The customizations this guide installs are already checked in
> under `.github/` (instructions, agents, the `synai-goal-loop` skill) and
> `.vscode/settings.json`. The ZIP overlay steps below are kept as the
> original installation record and for setting up a fresh machine. This file
> was `COPILOT_SETUP.md` at the repository root until 2026-12-01. How agents
> should read the documentation is described in
> [contributing](../../development/contributing.md#before-you-change-anything).

This overlay is based on the public `bswiat1218/SynAI` repository at commit `ed928a31545aaad4119bedb2ad92066b506c9f80` (2026-10-14). It does not modify your local workspace or GitHub repository until you extract the files into the checkout.

## Safe install (Linux)

1. Review the file contents. From your local SynAI repository root, inspect the current worktree: `git status --short --branch`.
2. Extract the ZIP **at the SynAI repository root** using `unzip -n /path/to/SynAI_Copilot_Customizations.zip`. `-n` skips existing files instead of overwriting them. Confirm you are extracting the archive's *contents*, not adding an extra parent folder.
3. Use `git status --short`, `git diff --check` and VS Code's `Chat: Open Customizations` to confirm the instructions, agents and skill were discovered. Only commit reviewed files if you want them version-controlled.
4. If a customization file already exists locally, merge its useful rules manually rather than replacing it.

## Advanced Autopilot

- Open VS Code, update VS Code and GitHub Copilot to builds that support the new Copilot harness, and sign in.
- Press `Ctrl+Shift+P` and run `Preferences: Open User Settings (JSON)` (or `Preferences: Open Workspace Settings (JSON)` for just SynAI).
- Add `"chat.autopilot.advanced.enabled": true`. This overlay already adds it to `.vscode/settings.json` for this workspace.
- Run `Developer: Reload Window` if the setting or customizations do not appear.
- Open Chat, choose the **Copilot harness**, select **Autopilot** mode, and use **Assisted** approvals; choose `SynAI Engineer` in the custom agent selector, then choose your preferred available model from VS Code's actual model picker.
- Try `Chat: Open Customizations`: under Workspace, confirm `SynAI Engineer`, `SynAI Security Reviewer`, and `synai-goal-loop` appear without validation errors.
- Dry-run before the big milestone: ask SynAI Engineer to identify the Phase 13F-A.5 authoritative matrix, name the test commands it would run, and summarize blocked external approval gates **without editing or executing anything**.

## Important distinctions

- **Advanced Autopilot** checks whether a request is complete after each turn; it does not independently review code or grant permissions.
- The Copilot harness uses agent skills for reusable workflows; it does **not** consume `.prompt.md` files as a native prompt mechanism. We keep the complete revised Phase 13 prompt as a skill reference file rather than a misleading `.prompt.md` command.
- Project instruction files are guidance, not enforcement. Assisted approvals and sandboxing complement (but do not replace) an independently verified VM authorization manifest.
- The packaged `.vscode/settings.json` defaults new Copilot sessions in SynAI to Autopilot with assisted approvals. Remove the `chat.defaultConfiguration` entry if you prefer selecting Autopilot manually for each session.
- Sandboxing is enabled for default Copilot tools; test/build prerequisites may need separate configuration. Do not turn off isolation just to force a live VM/security test through.
- The reviewer custom agent is read-only (`read`, `search`). Separate-agent invocation is not automatically a distinct model, and it cannot itself claim executed test results. For a *different-model* review, select a distinct model explicitly in a separate chat/session if available.
- Local harness settings such as `chat.permissions.default` are not the Copilot harness mode setting; prefer `chat.defaultConfiguration` for Copilot.

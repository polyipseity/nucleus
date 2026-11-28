# Harness capability status

Loaded bridge policy: `.agents/instructions/agents-and-skills.instructions.md`. This file holds the machine-checked status table.

## Prompt tools capability (continue / copy user prompt / repeat user prompt)

The machine-checked capability matrix is `src/modules/configs/harness-capabilities.json` (schema `harness-capabilities.schema.json`); truthfulness rules are enforced by `tests/scripts/harness-capability-truth-tests.sh`.

## Notification capability rows

Every harness also declares `notifications`: each row names a contract event (`needs-input`, `approval`, `done`), the surface, and the tracked adapter path that invokes `nucleus-utils harness send-notification` or `nucleus-utils harness continue-turn`. An empty list means the harness has no notification adapter. The truth suite rejects a row whose path is missing or does not reach the contract. The copy-paste recipe for an unmanaged harness is in `harness-adapters.md`.


Commands and modes, where implemented: `/continue`, `/copy-user-prompt [sent|queued|pick]`, `/repeat-user-prompt [sent|queued|pick]` (default `sent`). `pick` resolves by the harness-specific implementation described below; cancel/empty states are one-line/no-op as implemented.

| Harness | Status | Implementation / evidence | Notes |
| --- | --- | --- | --- |
| Pi | Implemented | `src/users/default/pi/extensions/prompt-tools.ts` (unit-tested). | `sent` = last user-role message in the session branch; `queued` = newest prompt in `<nucleus user root>/state/harness-bridge/commands/pi/*.json` (read without consuming). Picker uses TUI selection per implementation. |
| OpenCode v2 | Implemented (minimum `@opencode/cli` / plugin contract 2.3.0) | TUI plugin `src/users/default/opencode/plugins/prompt-tools/tui.js` (seeded/wired by `src/modules/agents.nix`, `src/users/default/opencode/opencode.jsonc`; bun tests `tests/users/default/opencode/plugins/prompt-tools.test.ts`). v2 contract: `.superpowers/sdd/plan/reports/opencode-v2-contract.md`. | `sent` from session message list, `queued` from pending/bridge queue per implementation; clipboard exec with visible fallback. Live v2 TUI runtime verification may be environment-limited; no silent no-op commands. |
| Claude Code | Implemented (mod; minimum CLI version recorded for provisioning: winget/lock `Anthropic.ClaudeCode` 2.1.318, npm 2.1.325 observed during planning) | Mod `src/users/default/claude/plugins/nucleus-prompt-tools/` (`.claude-plugin/plugin.json`, `hooks/hooks.json` modules `./register.js`, `hooks/register.js`; tests `tests/users/default/claude/plugins/prompt-tools.test.ts`), enabled via `src/users/default/claude/settings.json` `extraKnownMarketplaces`/`enabledPlugins` and deployed with marketplace/plugin by POSIX `src/modules/shell/default.nix` and Windows `src/platforms/Windows/modules/user/Sync-ClaudeConfig.ps1`. | `pick` is deterministic (queued if present, else sent): no verified mod dialog/picker API was found in available docs/repo evidence (see `.superpowers/sdd/plan-2026-11-16T173103-deferrals/reports/C1-report.md`), so no picker UI is claimed. `sent` detection is best-effort across runtime shapes. `/continue` assumes harness queueing while busy and needs one on-host check on a machine with the Claude CLI. |
| Cursor | Verdict: not implementable (K3) | Artifacts: `src/users/default/cursor/hooks.json` (decide-call/continue-turn hooks only); `src/scripts/configs/symlink-cursor-config.sh` maps `src/users/default/agents/prompts/*.prompt.md` to `~/.cursor/commands/*.md` (prompt-only surface). | Rejected by ruling R6/R9: prompt files are not an acceptable command mechanism. Not an oversight. |
| VS Code Copilot | Verdict: not implementable (K3) | Artifacts: `src/users/default/agents/hooks/harness-notify.json` (PreToolUse/Stop hooks only). VS Code chat participant API is deprecated and unsupported in the Copilot harness; prompt-file surfaces are the same excluded mechanism. | Rejected by ruling R6/R9: prompt files are not an acceptable command mechanism. Not an oversight. |
| Hermes | Implemented (queued-only copy prompt) | Plugin command `/harness prompts [index]` in `src/users/default/hermes/plugins/harness-bridge/__init__.py` (unit-tested); copies selected queued prompt via `harness-clipboard`. | Numbered reverse-chronological list of queued prompts only; sent history unavailable because the plugin API exposes no message history. No queue consumption; no `continue` or `repeat-user-prompt` command. |

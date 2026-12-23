---
description: "Reference: capability names to concrete harness tools, agents, and directories. Read when a prompt or instruction names a capability and the running harness is unknown."
name: "Harness Adapters"
---

# Harness adapters

Prompt bodies name capabilities, never one harness's surface. Resolve each capability here for the harness that is running. When a capability is unmapped for the current harness, say so and stop; do not guess a tool name and do not quietly map one scope onto another.

This file is user scope, deployed to `~/.agents/instructions/`, so it applies in every repository; rules that belong to one repository stay in that repository's `.agents/instructions/`.

| Capability | Pi | VS Code Copilot |
| --- | --- | --- |
| Session memory | directory `~/.pi/agent/memory/session`; one file per entry, named by the workflow | `/memories/session/` |
| Memory operations | `memory_write`, `memory_read`, and `memory_search` when the extension is installed; its entries are plain files under the directory above, so file tools read and write the same store | the memory API (`view`, `create`, `str_replace`, `delete`, `rename`) with `/memories/` paths; file tools must not drive it |
| Repo memory | none | `/memories/repo/` |
| Durable memory | `memory_write`, `memory_read`, `memory_search`, `scratchpad` (`MEMORY.md`, `daily/`, `SCRATCHPAD.md`) | `memory` tool on the `/memories/` root |
| Child agent | `subagent` tool | `runSubagent` |
| Research child (read-only recon) | `scout`, or `reviewer` when the child must not write at all | `Explore` |
| Implementation child | `worker` | `General Purpose` |
| Review child | `reviewer` (no edit or write tools) | `code-review` |
| Diagnostics after an edit | none built in, so rely on the compiler, linter, or test command | `get_errors` after each editing round |
| Batch edit | `edit` with several replacements in one call | `multi_replace_string_in_file` |
| File edit | `edit`, `write` | `replace_string_in_file`, `multi_replace_string_in_file`, `create_file` |
| Shell | `bash` | `run_in_terminal` |
| Skill | `/skill:<name>`, or read the `SKILL.md` | `skill:` invocation, or read the `SKILL.md` |
| Read-only mode | `/plan` blocks `edit`, `write`, and unsafe bash | no harness mode; obey the standing orders boundary |
| Model pin | `subagents.modelScope` in settings, allow `inherit` only | model picker; the owner's choice is the only authority |
| Continue turn | `/continue` (prompt-tools extension; falls back to `sendUserMessage(" ")` when no retry/resume API is verified) | no verified command surface in this repository; use harness-native controls if available, otherwise state the gap |
| Copy user prompt | `/copy-user-prompt [sent\|queued\|pick]` (default `sent`; clipboard exec with selectable-text fallback) | no verified command/history/clipboard surface in this repository; state the gap |
| Repeat user prompt | `/repeat-user-prompt [sent\|queued\|pick]` (default `sent`; confirms while streaming, resubmits as a new user turn) | no verified command/history/resubmit surface in this repository; state the gap |

`scout` ships `write` for its `context.md` artifact, so it is not a read-only child. Use `reviewer` when the boundary forbids any write.

A session-memory entry is one file whose name the workflow chooses, so `plan-<datetime>.md` and `checkpoint-<datetime>.md` are the same filename on every harness and only the directory above differs.

opencode, Cursor, Claude Code, Hermes, and CLI agents have no verified mapping for most capabilities in this repository. State the gap and use repository files instead of an unverified tool name.

## Approval decisions and native rendering

`nucleus utils harness request-approval` prints one typed decision document on stdout. The typed decision contract has six fields: `version`, `decision`, `reason`, `source`, `timeouts`, and `timedOutSources`. `decision` is `allow`, `deny`, or `ask`. `source` is `prompt`, `hermes`, `all-timeouts`, `resolver-error`, or `none`. Sources default to `["prompt","hermes"]`. Hermes waits 300 seconds and the terminal prompt waits 600 seconds as independent races, so the first answer wins. When both `hermes` and `prompt` time out, the document is a typed `deny` with source `all-timeouts` and reason `all approval sources timed out (hermes 300s, prompt 600s)`. A resolver error is a typed `deny` with source `resolver-error`. The decision is not encoded in stderr.

`nucleus utils harness decide-call <harness>` renders the typed document in the harness's own vocabulary. Cursor receives `{"permission":"allow"|"ask"|"deny"}`. Claude Code and VS Code Copilot receive `hookSpecificOutput.permissionDecision` with `hookSpecificOutput.permissionDecisionReason` from the typed reason. Pi, OpenCode, Codex, and other harnesses consume the typed document itself. Hooks print one document and exit 0 on every path.

## Hermes profiles and nucleus skills

WHY: Hermes reads the upstream filename config.yaml; the repo sources are config.yml.
The local CLI profile uses `~/.hermes/config.yaml`, `~/.hermes/.env`, and `~/.hermes/skills/`. The gateway profile uses `~/.hermes/profiles/gateway/config.yaml`, `~/.hermes/profiles/gateway/.env`, and `~/.hermes/profiles/gateway/skills/`. Each profile reads its own `.env`. <!-- Hermes owns SOUL.md and seeds it when absent. --> Use `hermes model` for the CLI model picker and `hermes --profile gateway gateway status` for the gateway.

The six nucleus skill bundles live in `.agents/skills/<name>/SKILL.md`: `nucleus-citation`, `nucleus-harness`, `nucleus-platform`, `nucleus-policy`, `nucleus-service`, and `nucleus-vm`. Hermes links resolve those project-scope bundles into both the CLI and gateway profiles. On POSIX hosts, apply seeds the bundles into both Hermes profiles.

On Windows, apply writes the gateway autostart to the HKCU Run value `nucleus-hermes-gateway` with the command `hermes --profile gateway gateway run --replace`. Log off and on after a command change.

## Prompt tools capability (continue / copy user prompt / repeat user prompt)

The machine-checked capability matrix is `src/nucleus_utils/configs/harness-capabilities.json` (schema `harness-capabilities.schema.json`); truthfulness rules are enforced by `tests/test_harness_capability_truth.py`.

Commands and modes, where implemented: `/continue`, `/copy-user-prompt [sent|queued|pick]`, `/repeat-user-prompt [sent|queued|pick]` (default `sent`). `pick` resolves by the harness-specific implementation described below; cancel/empty states are one-line/no-op as implemented.

| Harness | Status | Implementation / evidence | Notes |
| --- | --- | --- | --- |
| Pi | Implemented | `src/users/default/pi/extensions/prompt-tools.ts` (unit-tested); active extensions alongside it: `harness-approval.ts` (approval gate), `harness-notify.ts` (notification adapter), and `safe-delete.ts` (deletion filter gate). | `sent` = last user-role message in the session branch; `queued` = newest prompt in `<nucleus user root>/state/harness-bridge/commands/pi/*.json` (read without consuming). Picker uses TUI selection per implementation. |
| OpenCode v2 | Implemented (minimum `@opencode/cli` / plugin contract 2.3.0) | TUI plugin `src/users/default/opencode/plugins/prompt-tools/tui.js` (seeded/wired by `src/nucleus_utils/agents.nix`, `src/users/default/opencode/opencode.jsonc`; bun tests `tests/src/users/default/opencode/plugins/prompt-tools/prompt-tools.test.ts`). | `sent` from session message list, `queued` from pending/bridge queue per implementation; clipboard exec with visible fallback. Bun unit tests exercise exports, command registration, and handlers with a fake TUI context; live OpenCode v2 TUI runtime is unverified. No silent no-op commands. |
| Claude Code | Implemented (mod; minimum CLI version recorded for provisioning: winget/lock `Anthropic.ClaudeCode` 2.1.318, npm 2.1.325 observed) | Mod `src/users/default/claude/plugins/nucleus-prompt-tools/` (`.claude-plugin/plugin.json`, `hooks/hooks.json` modules `./register.js`, `hooks/register.js`; tests `tests/src/users/default/claude/plugins/nucleus-prompt-tools/hooks/prompt-tools.test.ts`), enabled via `src/users/default/claude/settings.json` `extraKnownMarketplaces`/`enabledPlugins` and deployed with marketplace/plugin by POSIX `src/nucleus_utils/shell/default.nix` and Windows `src/nucleus_windows/user_configs.py`. | `pick` is deterministic (queued if present, else sent): no verified mod dialog/picker API was found in available docs/repo evidence, so no picker UI is claimed. `sent` detection is best-effort across runtime shapes. `/continue` assumes harness queueing while busy and needs one on-host check on a machine with the Claude CLI. |
| Cursor | Verdict: not implementable (K3) | Artifacts: `src/users/default/cursor/hooks.json` (decide-call/continue-turn hooks only); `nucleus utils editors sync-cursor` maps `src/users/default/agents/prompts/*.prompt.md` to `~/.cursor/commands/*.md` (prompt-only surface). | Rejected by ruling R6/R9: prompt files are not an acceptable command mechanism. Not an oversight. |
| VS Code Copilot | Verdict: not implementable (K3) | Artifacts: `src/users/default/agents/hooks/harness-notify.json` (PreToolUse/Stop hooks only). VS Code chat participant API is deprecated and unsupported in the Copilot harness; prompt-file surfaces are the same excluded mechanism. | Rejected by ruling R6/R9: prompt files are not an acceptable command mechanism. Not an oversight. |
| Hermes | Implemented (queued-only copy prompt) | Plugin command `/harness prompts [index]` in `src/users/default/hermes/plugins/harness-bridge/__init__.py` (unit-tested); copies selected queued prompt via `nucleus utils copy-to-clipboard`. | Numbered reverse-chronological list of queued prompts only; sent history unavailable because the plugin API exposes no message history. No queue consumption; no `continue` or `repeat-user-prompt` command. |

## Prompt invocation names

Pi derives the command name from the filename, so `commit-staged.prompt.md` is invoked as `/commit-staged.prompt`. The suffix is load-bearing: Cursor's sync maps `*.prompt.md` to `*.md` commands. Quote the full command name when telling the owner how to invoke a workflow.

## Sandbox context change notice (`nucleus utils harness report-sandbox`)

`nucleus utils harness report-sandbox <harness> [--format <text|claude|cursor|check>] [--session-id <id>]` records per-harness, per-session sandbox state under `<USER root>/state/harness-bridge/sandbox/<harness>.json` and emits context on the first observation or a sandboxed/unsandboxed transition. Injection is gated by `sandbox-context.inject-on-change` (default `true`); when off, the record still advances but nothing is emitted.

| Harness | Injection hook | Recording | Notes |
| --- | --- | --- | --- |
| Pi | `context` event in `src/users/default/pi/extensions/sandbox-context.ts` when the last message is a user message (`--format text`) | Yes | Session id defaults to `default` when unavailable. |
| Claude Code | `UserPromptSubmit` hook in `src/users/default/claude/settings.json` (`--format claude`, `hookSpecificOutput.additionalContext`) | Yes | Verified against Claude Code hooks documentation: `UserPromptSubmit` hooks inject prompt-visible context via `{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"..."}}` (<https://code.claude.com/docs/en/hooks-guide>, "Automate actions with hooks" JSON output example). |
| Cursor | None wired | Yes, via `harness decide-call`/`harness continue-turn` side effects (`--format check`) | `beforeSubmitPrompt` prompt-visible context injection protocol was not verified for prompt-visible context injection in this repository, so no prompt-injection hook is wired and `--format cursor` records without emitting. Missing prompt-injection hook: a verified `beforeSubmitPrompt` (or equivalent) prompt-visible context-injection protocol. |
| VS Code Copilot | None | Yes, via `harness decide-call`/`harness continue-turn` side effects (`--format check`) | No prompt-submission context-injection hook is available in the configured hook set (`PreToolUse`/`Stop` only). Missing hook: a prompt-submission context-injection hook. |
| OpenCode | None wired | Yes, best-effort via `src/users/default/opencode/plugins/harness-notify/server.js` (`harness report-sandbox opencode --format check` on observed v2 bus events) | Prompt-visible context injection hook not verified for the v2 plugin/TUI contract; prompt injection remains record-only. |
| Hermes | None | Yes, best-effort via `src/users/default/hermes/plugins/harness-bridge/__init__.py` (`harness report-sandbox hermes --format check` on `/harness` command handling) | No prompt-submission hook for injecting prompt-visible context into Hermes conversations. Missing hook: a prompt-submission context-injection hook. |

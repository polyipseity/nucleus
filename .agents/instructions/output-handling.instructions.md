---
description: "Use when creating scripts, tests, or modules that produce console output or logs."
name: "Output and Error Handling"
applyTo: "scripts/**, src/**, tests/**"
alwaysApply: true
---

# Output and error handling

Severity depends on whether the host is correct without the operation. ERROR hard-fails required convergence or config work: POSIX `die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`. It covers `src/` privilege gaps, inverse-family elevated runs, activation convergence, secrets and identity, symlink and ACL hardening, missing Jellyfin admin token, stale Tier 2 allow or deny entries, missing preflight tools, and cloud-drive path conflicts. Activation never warns past a required failure.

WARNING is best-effort work safe to skip and needs `# check-suppress:suppression_doc: <reason>`. INFO and NOTICE cover progress, success, and dry runs, never failures. Never downgrade an error because it is inconvenient, never `|| true`, `2>/dev/null`, or `-ErrorAction SilentlyContinue` without annotation, and never substitute a default for a missing or failed value. Every warning and error has a disposition: `fix`, `upstream`, `by-design`, or `consequence`, with the evidence line.

## Formats and streams

F1 is `[<ts> ]<cmd>: [<level>: ]<msg>` with optional dim timestamp, command label, and `notice`/`error`/`warning`/`[dry-run]` levels; errors and warnings go to stderr and others to stdout. Source labels follow `.agents/instructions/step-runner.instructions.md`, with child text verbatim and a trailing partial line flushed as `label: <partial>`. Python writes through `nucleus.core.output` and `nucleus.core.steps.Reporter`; PowerShell entry points write F1 directly.

`nucleus apply` shows warnings, errors, and one failure summary by default; POSIX apply adds stage start and result lines and Windows adds none; a hidden stage adds a newest-line transient drawn only on a terminal and a heartbeat on stderr, and `--verbose` streams every stage or only `--verbose=<stage>`, with one per-run log.

Every nucleus-owned message says what happened and what the operator should do about it. The rule covers messages emitted through `nucleus.core.output` and the PowerShell F1 writers; verbatim child text is not a nucleus message. No semicolons and no parentheses, because both hide a second fact or an aside: split it into another line or drop it. One fact per line. Do not restate what the closing line or the failure summary already prints, and never print the same line twice. A probe's text is an answer, not a message, so it is never shown. Suppress a justified exception with `# check-suppress:message_wording: <reason>`.

Logs use `services.json` roots (`<root>/logs`); `stdout.log`/`stderr.log` stay paired. Color uses shared helpers only: `NO_COLOR` disables, `FORCE_COLOR`/`CLICOLOR_FORCE` enables, redirected output stays plain, and raw ANSI, `tput`, `echo -e`, and `[char]27` stay banned.

`nucleus.core.stream.run` is the child runner: `Display.LIVE` forwards immediate unbuffered child output under the caller's label; `Display.HIDDEN` stays silent and needs a `HiddenReason` (`SECRET`, `PROTOCOL`, or `BACKGROUND`); live output never announces argv or stdin. `nucleus check` and `nucleus test` stream steps under per-step labels. Lock waits are bounded only after their marker. `SudoSession` prompts only via a controlling terminal; strict callers fail without a cached ticket and never prompt. Nucleus labels omit `nucleus:`; shell integration uses `nucleus: <integration>:` prefixes and plain logs. Rules: `privilege-policy.md`, `shell-execution-policy.md`.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

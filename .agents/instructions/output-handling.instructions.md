---
description: "Use when creating scripts, tests, or modules that produce console output or logs."
name: "Output and Error Handling"
applyTo: "scripts/**, src/**, tests/**"
alwaysApply: true
---

# Output and error handling

Severity depends on whether the host is correct without the operation. ERROR hard-fails required convergence or config work: POSIX `die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`. It covers `src/` privilege gaps and activation convergence. Activation never warns past a required failure.

WARNING is best-effort work safe to skip and needs `# check-suppress:suppression_doc: <reason>`. INFO and NOTICE cover progress, success, and dry runs, never failures. Never downgrade an error, never `|| true`, `2>/dev/null`, or `-ErrorAction SilentlyContinue` without annotation, and never substitute a default for a missing or failed value.

## Formats and streams

F1 is `[<ts> ]<cmd>: [<level>: ]<msg>` with optional dim timestamp, command label, and `notice`/`error`/`warning`/`[dry-run]` levels; errors and warnings go to stderr and others to stdout. Source labels follow `step-runner.instructions.md`, with child text verbatim and a partial line flushed as `label: <partial>`. Python writes through `nucleus.core.output`; PowerShell entry points write F1 directly.

Formatting is rich on a terminal. Stage rules carry the display name, and results carry a tick or cross, the elapsed time, and a bold green or red name. Child lines dim under a bold label, and the live row shows the spinner with elapsed time and output age. Non-terminal sinks stay plain; other encodings get ASCII glyphs.

`nucleus apply` shows warnings, errors, and one failure summary by default; POSIX apply adds a stage rule and tick or cross result per stage and Windows adds none. Hidden stages share one transient row and heartbeat through `Progress`. The row is terminal-only and erased before another line. The heartbeat keeps a hidden stage silent no longer than its interval. `--verbose` streams every stage or `--verbose=<id>`.

Every step and stage has a kebab-case id for selection and a lower-case display name printed in the log, from `nucleus.core.identity` or the command's stage table. The run log holds plain complete lines; transient rows and ANSI stay on the terminal. The manual is framed by two full-width rules with a verbatim body.

Every nucleus-owned message says what happened and what to do about it; verbatim child text is not a nucleus message. No semicolons or parentheses. One fact per line. Never restate the closing line or the failure summary. A probe's text is an answer, never a message. Suppress a justified exception with `# check-suppress:message_wording: <reason>`.

`nucleus.core.output` formats every nucleus line and its shared bold helper formats a label; nothing else writes SGR or erase bytes and step 12 enforces both.

Logs use `services.json` roots (`<root>/logs`); `stdout.log`/`stderr.log` stay paired. `NO_COLOR` disables colour and `FORCE_COLOR`/`CLICOLOR_FORCE` enables it; redirected output stays plain and raw ANSI stays banned.

`nucleus.core.stream.run` is the child runner: `Display.LIVE` forwards unbuffered child output under the caller's label; `Display.HIDDEN` stays silent and needs a `HiddenReason` (`SECRET`, `PROTOCOL`, or `BACKGROUND`). `SudoSession` prompts only via a controlling terminal; strict callers fail without a cached ticket and never prompt. Shell integration prefixes terminal lines with `nucleus: <label>:` through `output.format_integration_line`, which bolds that label, while plain activity logs keep `<timestamp> <label>:` with no owner token.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

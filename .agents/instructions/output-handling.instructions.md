---
description: "Use when creating scripts, tests, or modules that produce console output or logs."
name: "Output and Error Handling"
applyTo: "scripts/**, src/**, tests/**"
alwaysApply: true
---

# Output and error handling

ERROR hard-fails anything a correct host requires: POSIX `die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`. It covers `src/` privilege gaps and activation convergence, which never warns past a required failure.

WARNING is best-effort work and needs `# check-suppress:suppression_doc: <reason>`. INFO and NOTICE cover progress, success, and dry runs, never failures. Use `|| true`, `2>/dev/null`, or `-ErrorAction SilentlyContinue` only annotated, and never default a missing or failed value.

## Formats and streams

F1 is `[<ts> ]<cmd>: [<level>: ]<msg>` with optional dim timestamp and label, levels `notice`/`error`/`warning`/`[dry-run]`, errors and warnings to stderr, others to stdout. Source labels follow `step-runner.instructions.md`, child text stays verbatim, a partial line flushes as `label: <partial>`, Python writes through `nucleus.core.output`, PowerShell writes F1 directly.

Phase rules carry the name; results show a tick or cross, elapsed time, and bold green or red name. Child lines dim under a bold label. The terminal-only live row shows a spinner, bold name, dim elapsed and age, newest line unpainted, erased before another line. Non-terminal sinks stay plain, others ASCII.

`nucleus apply` shows warnings, errors, and one failure summary; POSIX frames phases and steps, Windows only the manual phase. Every host runs `pre-apply`, `apply`, `post-apply`, then `manual` with one `manual steps` step. Progress frames never print skip wording: an idle step still closes done, and a missing tool for a requested action fails its step. A transient row and 15-second heartbeat name the running step. POSIX log path prints at open, close, failure. `--verbose` streams every phase or `--verbose=<id>`. `nucleus gc` runs each step individually and runs on past failures.

Every phase and step has one `Identity` in `nucleus.core.identity` or the command's phase table: a kebab-case id only as specific as the concept, a natural-sentence-case name capitalizing only proper nouns and acronyms (`AI`, `GC`, `Jellyfin`, `Caddy`), never an automatic first-word capital. The run log holds plain lines only, no transient rows or ANSI. The manual body prints verbatim in its step.

Every nucleus-owned message says what happened and what to do; child text is not one. No semicolons or parentheses. One fact per line. Never restate the closing line or failure summary. A probe's text is an answer, not a message. Suppress a justified exception with `# check-suppress:message_wording: <reason>`.

`nucleus.core.output` formats every nucleus line and its bold helper every label; nothing else writes SGR or erase bytes, enforced by step 12.

Logs use `services.json` roots (`<root>/logs`); `stdout.log`/`stderr.log` stay paired. `NO_COLOR` disables colour, `FORCE_COLOR`/`CLICOLOR_FORCE` enables it, redirected output stays plain, and raw ANSI stays banned.

`nucleus.core.stream.run` runs children: `Display.LIVE` forwards unbuffered output under the caller's label; `Display.HIDDEN` stays silent and needs a `HiddenReason` (`SECRET`, `PROTOCOL`, `BACKGROUND`). `SudoSession` prompts only on a controlling terminal; strict callers fail without a cached ticket. Integration lines use `nucleus:` outside commands; plain logs keep none.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

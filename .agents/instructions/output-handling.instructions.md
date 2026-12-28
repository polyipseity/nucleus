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

F1 is `[<ts> ]<cmd>: [<level>: ]<msg>` with optional dim timestamp, command label, and `notice`/`error`/`warning`/`[dry-run]` levels; errors and warnings go to stderr and others to stdout. Source labels are `check:`, `test:`, `check[<NN> <step name>]:`, `test[<NN> <step id>]:`, `check[prepare]:`, and `test[prepare]:`, with levels inside the label, child text verbatim, and a trailing partial line flushed as `label: <partial>`. F4 is the step table; F5 `--json` carries integer `"version"` and `--list-*` prints one entry per line. Python writes through `nucleus.core.output` and `nucleus.core.steps.Reporter`; PowerShell entry points write F1 directly.

`nucleus apply` shows stage lines, warnings, errors, and one final failure summary by default; `--verbose` streams every stage and `--verbose=<stage>` only the selected stages, while the full run stays in one per-run log and a hidden failure gets a bounded tail. Logs live under roots from `services.json` (`<root>/logs`), with `nucleus logs` owning rotation, gzip, and 7d expiry (`NUCLEUS_LOG_EXPIRY`); per-stream `stdout.log` and `stderr.log` stay paired where captured. Color is semantic from shared helpers only: `NO_COLOR` disables, `FORCE_COLOR`/`CLICOLOR_FORCE` enables, otherwise terminals decorate and redirected output stays plain, with raw ANSI, `tput`, `echo -e`, and `[char]27` banned outside helpers.

A child that waits uses `nucleus.core.stream.run`: `Display.LIVE` announces the command and input, labels every forwarded line, flushes immediately, and keeps a copy; `Display.HIDDEN` requires a `HiddenReason` (`SECRET`, `PROTOCOL`, or `BACKGROUND`) and `process.run` is deleted. `nucleus check` and `nucleus test` stream every step live under per-step labels with no grouped headers or `--verbose` replay; `--quiet` suppresses only test progress and the passing verdict. A store lock wait is bounded only after its marker. `SudoSession` prompts only via a controlling terminal; strict (`--non-interactive` before command or `NUCLEUS_NONINTERACTIVE=1`) callers fail without a cached ticket and never prompt. Nucleus labels omit `nucleus:`; shell integration uses `nucleus: shell:`. Rules: `privilege-policy.md`, `shell-execution-policy.md`.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

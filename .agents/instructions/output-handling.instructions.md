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

`nucleus apply` shows stage lines, warnings, errors, and one failure summary by default; `--verbose` streams every stage or only `--verbose=<stage>`, with one per-run log and bounded hidden-failure tail. Logs use `services.json` roots (`<root>/logs`); `nucleus logs` owns rotation, gzip, and expiry (`NUCLEUS_LOG_EXPIRY`); `stdout.log`/`stderr.log` stay paired; activity logs follow `.agents/skills/nucleus-policy/references/activity-logs.md`. Color uses shared helpers only: `NO_COLOR` disables, `FORCE_COLOR`/`CLICOLOR_FORCE` enables; terminals decorate, redirected output stays plain; raw ANSI, `tput`, `echo -e`, and `[char]27` banned outside helpers.

`nucleus.core.stream.run` is the child runner: `Display.LIVE` forwards immediate unbuffered child output under the caller's label, keeping a copy; `Display.HIDDEN` stays silent and needs a `HiddenReason` (`SECRET`, `PROTOCOL`, or `BACKGROUND`); `process.run` is deleted; live output never announces argv or stdin. `nucleus check` and `nucleus test` stream steps under per-step labels with no grouped headers or `--verbose` replay; `--quiet` hides only test progress and the passing verdict. Store lock waits are bounded only after their marker. `SudoSession` prompts only via a controlling terminal; strict (`--non-interactive` before command or `NUCLEUS_NONINTERACTIVE=1`) callers fail without a cached ticket and never prompt. Nucleus labels omit `nucleus:`; shell integration uses `nucleus: <integration>:` prefixes and plain logs. Rules: `privilege-policy.md`, `shell-execution-policy.md`.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

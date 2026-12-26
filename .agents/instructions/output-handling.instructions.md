---
description: "Use when creating scripts, tests, or modules that produce console output or logs."
name: "Output and Error Handling"
applyTo: "scripts/**, src/**, tests/**"
alwaysApply: true
---

# Output and error handling

ERROR hard-fails required convergence: POSIX `die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`. It covers `src/` privilege gaps, activation failures, secrets, hardening, missing Jellyfin token, stale Tier 2 entries, missing preflight tools, and cloud path conflicts. WARNING is skippable work with `# check-suppress:suppression_doc: <reason>`; INFO and NOTICE never report failures. Never downgrade an error, hide it with `|| true`, `2>/dev/null`, or `-ErrorAction SilentlyContinue`, or substitute a default. Each warning or error has disposition `fix`, `upstream`, `by-design`, or `consequence`.

Formats: F1 `[<ts> ]<cmd>: [<level>: ]<msg>` (errors/warnings to stderr); source labels `check:`, `test:`, `check[<NN> <step name>]:`, `test[<NN> <step id>]:`, `test[preflight]:`, and `check[prepare]:` with levels inside the label and child text verbatim after it (blank line `label:`, trailing partial flushed as `label: <partial>`); F4 table with check, cross, and en dash whose failure line names steps as `NN name` or `NN id`; F5 `--json` with integer `"version"` and `--list-*` one entry per line. Python writes through `nucleus.core.output` (`emit`, `Printer`, `Level`, `palette`), step commands write through `nucleus.core.steps.Reporter`, and children stream live through `child.run` or hidden `stream.run` with a reason; PowerShell entry points write F1 lines directly, errors and warnings to stderr.

Color is semantic: a single-quoted span renders blue and a URL underline cyan, from the named styles in `nucleus.core.output`; `NO_COLOR` disables, `FORCE_COLOR`/`CLICOLOR_FORCE` enable, and raw ANSI, `tput`, `echo -e`, and `[char]27` are banned outside helpers (step 12). Logs: per-stream `stdout.log` and `stderr.log` under roots from `services.json`; `nucleus logs` owns rotation, gzip, and 7d expiry (`NUCLEUS_LOG_EXPIRY`). Passthrough categories are in the reference.

A child process that waits uses `nucleus.core.stream.run` with `Display.LIVE`: announce the command and input before launch, prefix every forwarded line with its source label, stream stdout and stderr immediately, flush every write, and keep a copy for inspection. `Display.HIDDEN` requires a `HiddenReason` of `SECRET`, `PROTOCOL`, or `BACKGROUND`; there is no short-probe exemption and `process.run` is deleted. `nucleus check` and `nucleus test` stream every step live with per-step labels (`check[NN name]:`, `test[NN id]:`), no grouped section headers, and no `--verbose` replay; `--quiet` suppresses test progress and the success line only. A store lock wait is bounded only after its marker, and interactive commands such as `nucleus apply` and standalone `nucleus svc` authenticate sudo once and stay noninteractive after that; noninteractive invocations never prompt.

Details: `.agents/skills/nucleus-policy/references/output-handling.md`.

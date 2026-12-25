---
description: "Use when creating scripts, tests, or modules that produce console output or logs."
name: "Output and Error Handling"
applyTo: "scripts/**, src/**, tests/**"
alwaysApply: true
---

# Output and error handling

Severity depends on whether the host is correct without the operation. ERROR hard-fails required convergence or config work: POSIX `die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`. It covers `src/` privilege gaps, inverse-family elevated runs, activation convergence, secrets and identity, symlink and ACL hardening, missing Jellyfin admin token, stale Tier 2 allow or deny entries, missing preflight tools, and cloud-drive path conflicts. Activation never warns past a required failure.

WARNING is best-effort work safe to skip and needs `# check-suppress:suppression_doc: <reason>`. INFO and NOTICE cover progress, success, and dry runs, never failures. Never downgrade an error because it is inconvenient, never `|| true`, `2>/dev/null`, or `-ErrorAction SilentlyContinue` without annotation, and never substitute a default for a missing or failed value. Every warning and error has a disposition: `fix`, `upstream`, `by-design`, or `consequence`, with the evidence line.

## Message formats

F1: `[<ts> ]<cmd>: [<level>: ]<msg>`; timestamp optional and dim, `<cmd>` is the command label such as `nucleus apply` or `check`. Levels `notice`, `error`, `warning`, `[dry-run]`; `done` prints nothing. Errors and warnings go to stderr, others stdout. Python commands write through `nucleus.core.output`; single-file helpers use `nucleus utils output <verb>` (`say`, `notice`, `error`, `warn`, `dry-run`, `done`, `die`), whose label comes from `--label` or `NUCLEUS_OUTPUT_LABEL`. PowerShell entry points write F1 lines directly, errors and warnings to stderr. Help and usage text has no `cmd:` prefix.

Check and test source labels replace F2 and F3: command-level lines use `check:` or `test:`, check step lines and child output use `check[<NN> <step name>]:`, test step lines and child output use `test[<NN> <step id>]:`, preflight probes use `test[preflight]:`, and prepare probes use `check[prepare]:`. Levels stay inside the F1 message, child text stays verbatim after the label, a blank line is `label:`, and a trailing partial line flushes as `label: <partial>` at EOF. Check and test steps stream live with no capture or replay; skips emit a step-labelled line and `test` progress emits step-labelled `started`/`finished (<duration>)`. `--quiet` on test suppresses only those progress lines and the passing verdict, never child output, skips, errors, warnings, table, totals, or failure lines. F4 table: two-space indent, green check, red cross, yellow en dash for not applicable or not selected, dim labels, with failure names as `NN name` or `NN id`. F5 `--json` emits one JSON object or array with integer `"version"` via `jq` or `ConvertTo-Json -Compress`; `--list-*` emits one entry per line and exits 0; errors stay on stderr as F1.

## Color and logs

Sixteen named colors plus dim, underline (`4m`), underline-cyan (`4;36m`). Semantic coloring runs after the quote pass: URLs underline-cyan, single-quoted spans blue, regex only with no markup delimiters. Python commands color through `nucleus.core.output`; PowerShell colors through `$PSStyle`.

Non-empty `NO_COLOR` disables decoration; `FORCE_COLOR` other than `0` or `CLICOLOR_FORCE` enables it; otherwise per-stream tty and `TERM != dumb`. PowerShell also needs `$Host.UI.SupportsVirtualTerminal` and `-not [Console]::IsOutputRedirected`. The engine owns `NO_COLOR` and sets `$PSStyle.OutputRendering = PlainText`; output helpers must not mutate it. Color lives only in shared helpers; step 12 `src/nucleus_check/checks/repo_policy_pattern.py` `_logging_format` fails raw ANSI, `tput`, `echo -e`, `[char]27`, and backtick-e escapes outside the helper allowlist, which holds only `src/nucleus.core.output` plus `bootstrap-output.sh` and `bootstrap-output.ps1` for `scripts/bootstrap.*`; the bootstrap helper styles the command and level markers while passing the message verbatim.

Log roots come from `services.json` `$logging`, overridable with `NUCLEUS_LOG_DIR` and `NUCLEUS_SYSTEM_LOG_DIR`; NixOS services use journald. macOS and Windows capture each stream separately as `<dir>/stdout.log` and `<dir>/stderr.log`. Where captured, merging streams, dropping one, or discarding to `/dev/null` is prohibited; step 12 enforces the pair. `logging.capture` selects which streams are captured and drives display, rotation, and health-check, never destination shape.

`nucleus logs` owns rotation and expiry for every nucleus log, even files written directly by native writers. Rotation copy-truncates each `*.log` under a managed root, compresses with gzip when `compress` is true (`--max-files 0` truncates without archiving), expires archives after 7d by default (`NUCLEUS_LOG_EXPIRY`), and takes thresholds from `services.schema.json` `$logging`. Health-check rotates immediately past `maxSize`.

Sanctioned passthrough categories: third-party tools (nix, brew, cargo, git hooks, winget, adb, qemu), probe suppression, pwsh host rendering, vendored scripts, static doc, bootstrap, VM templates, Nix and Darwin activation, shell-init, framework-local PS1, daemon log writers, test harness, fixtures, status/diff/event-log, and documented tools (sops, rclone, tart, packer, duperemove, journalctl).

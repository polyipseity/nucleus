---
description: "Use when editing shell module configuration, zsh alias and function interaction, srt sandbox wrappers, or shell history rules."
name: "Shell Conventions"
applyTo: "src/nucleus_utils/shell/**, src/nucleus_utils/shell/**"
---

# Shell conventions

## zsh aliases and functions

zsh expands an alias before looking up a function, so a `shellAliases` entry silently shadows a function of the same name. Never add an alias matching a function in `initContent` or `initExtra`. For example, `eval $(thefuck --alias)` defines `fuck`, so an alias `fuck = "thefuck"` breaks it.

## Sandbox wrappers

srt parses its options anywhere on the line, including after the wrapped command. Every srt-wrapped command needs `--` before forwarded arguments: `srt command pi -- "$@"`. Without it `pi --help` shows srt help and `pi -c <arg>` drops the argument. `srt -c '<string>'` needs no separator. The zsh wrapper delegates to `src/nucleus_utils/shell_startup.py`, which keeps the `--` separator.

`pi-unrestricted` resolves the application from PATH explicitly. The zsh dispatcher resolves `pi` from PATH and runs it directly, bypassing the shell function. In PowerShell, `& pi` calls the wrapper and stays sandboxed, so use `Get-Command <name> -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1` and throw when nothing resolves. Nix puts a copy in every PATH entry, hence the narrowing.

## History exclusion

| Feature | zsh | PowerShell | cmd.exe |
| --- | --- | --- | --- |
| Space-prefixed commands | `setopt HIST_IGNORE_SPACE` | `-AddToHistoryHandler { ... }` | none |
| Consecutive duplicates | `setopt HIST_IGNORE_DUPS` | `-HistoryNoDuplicates` | none |

The zsh bring-up shim lives in `src/nucleus_utils/shell/init.zsh` and delegates policy to `src/nucleus_utils/shell_startup.py`; PowerShell lives in `src/nucleus_utils/shell/profile.ps1.in`. A new managed shell enables the equivalent.

## Execution and diagnostics

Evaluate policy in Python only when a command has a policy. A policy-bearing wrapper hands off with immediate `os.execve`, preserving the controlling terminal, signals, and exit status; no-policy commands run directly in zsh or PowerShell, `pi-unrestricted` uses `command pi "$@"`, and wrappers never use `Display.LIVE`, piped capture, or prefixed child lines. Hooks and probes stay silent on success; actionable diagnostics and visible changes use the semantic per-integration display names with the `nucleus:` owner token (`nucleus: shell integration:`, `nucleus: iCloud:`, `nucleus: completions:`, `nucleus: git hook installation:`) and matching plain log lines. Nucleus-owned command labels omit that prefix, including `scripts/prek_hooks.py`; `nucleus utils shell run-nix` stays an explicit live activation helper. `NUCLEUS_NONINTERACTIVE=1` leaves hooks active and makes privileged children fail strict instead of prompting. Full rules: `.agents/skills/nucleus-platform/references/shell-execution-policy.md` and `.agents/skills/nucleus-policy/references/activity-logs.md`.

---
description: "Use when editing shell module configuration, zsh alias and function interaction, srt sandbox wrappers, or shell history rules."
name: "Shell Conventions"
applyTo: "src/nucleus_utils/shell/**, src/nucleus_utils/shell/**"
---

# Shell conventions

zsh expands aliases before functions, so a `shellAliases` entry must never shadow a function from `initContent` or `initExtra` (`eval $(thefuck --alias)` defines `fuck`). srt parses its options anywhere, so wrapped commands need `--` before forwarded args (`srt command pi -- "$@"`); `srt -c '<string>'` needs none. The Python wrapper keeps that separator.

`pi-unrestricted` resolves the application explicitly: the zsh dispatcher resolves `pi` from PATH and runs it directly, PowerShell `Get-Command <name> -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1` and throw when empty. History rules: zsh `HIST_IGNORE_SPACE` / `HIST_IGNORE_DUPS`, PowerShell `-AddToHistoryHandler` / `-HistoryNoDuplicates`, cmd.exe none. New managed shells enable the equivalent.

Details: `.agents/skills/nucleus-platform/references/shell-conventions.md`.

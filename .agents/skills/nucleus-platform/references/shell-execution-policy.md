---
description: "Use when implementing, reviewing, or operating nucleus shell wrappers, direct command handoff, silent shell hooks, scoped Python policy, or shell diagnostic prefixes."
name: "Shell Execution Policy"
applyTo: "src/nucleus_utils/shell/**, src/nucleus_utils/shell_startup.py, src/nucleus_utils/shell.py, src/nucleus_macos/icloud_hooks.py, src/nucleus_macos/host/**"
---

# Shell execution policy

The interactive shell integration lives in `src/nucleus_utils/shell/init.zsh`, `src/nucleus_utils/shell/profile.ps1.in`, `src/nucleus_utils/shell.py`, and `src/nucleus_utils/shell_startup.py`. Wrappers enforce policy without turning an ordinary command into a traced nucleus child.

## Direct execution

Evaluate a shell policy in Python only when a command actually has a policy. A no-policy command is executed directly by zsh or PowerShell, and `pi-unrestricted` in zsh uses direct `command pi "$@"` with no Python trampoline. A policy-bearing wrapper resolves the policy first, then hands off with `shell_startup._exec(argv, environment)`: resolve `argv[0]` with `shutil.which`, preserve `argv`, and call `os.execve(path, list(argv), env)` immediately. The wrapper process is replaced in place, so the command keeps its controlling terminal, handles signals unchanged, and returns its own exit status. Return only on exec failure with the shell-style `<command>: command not found` status 127 or `<command>: cannot execute` status 126.

Wrapper commands never use `stream.run`, `Display.LIVE`, a `shell` label, piped capture, or line-prefix rewriting. `nucleus utils shell run-nix` is an explicit activation helper rather than an interactive wrapper and keeps its live `run-nix` label and eval-cache stream.

Hooks and probes stay silent on success. Git probes, prek probes, startup checks, and macOS xattr probes run hidden with `Display.HIDDEN`/`HiddenReason.BACKGROUND`, `capture_output`, or `nucleus_macos._support.capture`. Surface only actionable failures and real changes under the owning integration's label, with matching plain log lines. Do not disable shell hooks under `NUCLEUS_NONINTERACTIVE=1`; hooks remain active, and any privileged child they reach fails strict instead of prompting. Shell handoff preserves the marker and the controlling terminal.

## Policy and scoped Python

zsh installs one-line wrapper trampolines that delegate to `nucleus utils shell zsh-run-command`; PowerShell installs functions in the profile template. The policy still bans system-wide blocked tools, routes managed tools through their stable paths, keeps the srt wrapper with its `--` separator and `pi` policy, and preserves the deletion-safe wrappers. `zsh-mkdir-mark` only marks an already created directory after Darwin `mkdir()` has run `command /bin/mkdir`; it never creates directories and stays quiet outside iCloud configuration.

Python scope is active only when `VIRTUAL_ENV` or `CONDA_PREFIX` is nonempty. Inside that scope the wrapper runs the scoped `python`, `python3`, `pip`, or `pip3` application. Outside it, system-wide Python and pip are banned with `shell integration: error:` diagnostics and status 1. The pip diagnostic states the `VIRTUAL_ENV`/`CONDA_PREFIX` allowance only and makes no devShell claim. Python guidance may list `uv run`, `uv venv`, a pre-existing project venv, or a devShell that activates scoped Python. The PowerShell profile keeps its managed WinGet Python passthrough for `python` on Windows.

## Integration labels

Use two distinct label families:

- Nucleus-owned command labels omit `nucleus:`. Their F1 labels are `apply:`, `bootstrap:`, `svc:`, `gc:`, `check:`, `test:`, `utils:`, and similar command or step labels. Repository hook helpers in `scripts/prek_hooks.py` remain nucleus-owned and keep their `check`/`test` labels and `scripts/prek_hooks.py: error:` prefix. `shell_startup` policy errors are the shell integration case below.
- Provisioned shell integration uses semantic per-integration display-name labels and matching plain log lines. Terminal lines claim the `nucleus:` owner token ahead of the label (`nucleus: shell integration:`, `nucleus: iCloud:`, `nucleus: completions:`, `nucleus: git hook installation:`), while the matching plain log lines keep the label without the token: `shell integration:` for zsh and PowerShell wrappers, pip and Python bans, environment scrub messages, and shell profile warnings and errors; `iCloud:` for iCloud hooks and `zsh-mkdir-mark`; `completions:` for completion generation and deployment; `git hook installation:` for shell and apply hook installation. There is no umbrella `shell integration:` label for iCloud, completions, or git hooks. `prek` remains the tool name in executable names, `prek.toml`, `prek install`, and its srt allowlist, while logs and diagnostics use `git-hook-installation`. Interactive shell wrappers never print nucleus F1 step labels or prefix child output; labels and log formats live in `.agents/skills/nucleus-policy/references/activity-logs.md`.

Hidden shell-owned probe children carry their owning integration label (`iCloud` for xattr probes, `git hook installation` for git and prek probes), and successful probes still emit nothing. Other nucleus commands keep their own command label and never adopt `nucleus:` in front of it.

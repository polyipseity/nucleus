---
description: "Use when adding, renaming, or reviewing nucleus command-surface entries (subcommand dispatch, wrappers, completions, or the agent-host-shell wrapper). Covers the single-binary command surface, internal-invocation policy, Windows parity, completion generation, and the agent-host-shell wrapper location."
name: "Nucleus Command Surface"
applyTo: "src/flake.nix, scripts/**/*.sh, scripts/**/*.ps1, src/nucleus_utils/shell/**/*.sh, src/nucleus_utils/shell/**/*.ps1, src/nucleus_utils/shell/**/*.in, src/nucleus_utils/configs/**, src/nucleus_check/completions/**, src/nucleus_utils/shell/default.nix"
---

# Nucleus command surface

The repository ships one `nucleus` executable (`nucleus <command>`). `src/flake.nix` defines its one package through `writeNucleusShellApplication` / `mkNucleusPackage`; `nucleusAppsMac` and `nucleusAppsLinux` hold the single `nucleus` attr, and `nucleusCommandNames` derives from the attr names. There is no per-command app registration. `src/nucleus_check/completions/nucleus-apps.json` is the manifest carrying `["nucleus"]`; `packages.nucleus-apps` builds it and checks compare it byte-for-byte.

A service is never a public command. `camilladsp-heartbeat` is reached through the internal `nucleus svc daemon camilladsp-heartbeat` route its supervisor runs, and the store-path watchdog stays off PATH. A host manual names a hidden route only when an operator needs the direct form.

## Adding functionality

Stop at the first fit:

1. Not user-facing (library, daemon helper, activation step, or package-owned payload under `src/nucleus_utils/`): keep it a plain module or script, with no PATH command.
2. A variant of an existing command: add a subcommand to an existing package's dispatch under `src/nucleus/` (`pyproject.toml` `nucleus.commands` entry points, `CommandSpec` declared in `src/nucleus/core/cli.py`).
3. A new top-level concern: register a `src/nucleus_<name>/` package with its `nucleus.commands` entry point and `CommandSpec` declaration. An entry that must never be invoked by hand stays internal and is wired from its store path.

## Internal invocation

Internal code never calls a bare `nucleus-*` PATH command (there is none): use `nucleus.core.command.command_argv`, the package entry module, or the store path `${nucleusApps.nucleus}/bin/nucleus`. `nucleus bootstrap` installs Nix and base deps only, must not assume prior state, and must succeed on a bare machine. It hands off to apply through the `apply` subcommand once the deps exist, but apply is never a bootstrap dependency.

## Windows

`src/nucleus_windows/app_shim.py` converges the one managed `nucleus.cmd` shim in `%USERPROFILE%\.local\bin` from `nucleus-apps.json` and sweeps legacy `nucleus-*.cmd` shims when enabled. `src/nucleus_windows/entry.py` handles `nucleus apply`, refusing an already-elevated session and re-launching itself elevated through `ShellExecuteExW`; provisioning writes SYSTEM paths under `%ProgramData%\nucleus` in that elevated session. `src/nucleus_utils/shell/python-handover.ps1` is the checkout handover for a profile wrapper. `scripts/bootstrap.sh` and `scripts/bootstrap.ps1` are the one paired entry point.

## Completions

`nucleus_check.completions.generate` reads `src/nucleus_check/completions/nucleus-cli-spec.json` against the command list in `src/nucleus_check/completions/nucleus-apps.json` and writes both generated regions: the zsh completion files and the PowerShell flag inventory in `src/nucleus_utils/shell/profile.ps1.in`. Regenerate every committed completion artifact after a command-surface change; step `10-completions-fresh` and the flake checks fail on drift. Never hand-edit generated files.

## Agent host wrapper

The VS Code agent host wrapper is system-level, never per-user and never symlinked from `src/users/`. POSIX installs it into the SYSTEM root bin (`/Library/Application Support/nucleus/bin/nucleus-agent-host-shell` on macOS, `/var/lib/nucleus/bin/nucleus-agent-host-shell` on NixOS) from `src/nucleus/posix/agent-host-shell.nix`; Windows uses `%ProgramData%\nucleus\bin\nucleus-agent-host-shell.ps1` from `src/nucleus_windows/system_misc.py`. It remains a wrapper file (documented exception, not a nucleus app) because the VS Code setting consumes a path and cannot pass command arguments.

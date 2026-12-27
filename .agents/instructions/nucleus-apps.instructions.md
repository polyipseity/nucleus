---
description: "Use when adding, renaming, or reviewing nucleus command-surface entries (subcommand dispatch, wrappers, completions, or the agent-host-shell wrapper). Covers the single-binary command surface, internal-invocation policy, Windows parity, completion generation, and the agent-host-shell wrapper location."
name: "Nucleus Command Surface"
applyTo: "src/flake.nix, scripts/**/*.sh, scripts/**/*.ps1, src/nucleus_utils/shell/**/*.sh, src/nucleus_utils/shell/**/*.ps1, src/nucleus_utils/shell/**/*.in, src/nucleus_utils/configs/**, src/nucleus_check/completions/**, src/nucleus_utils/shell/default.nix"
---

# Nucleus command surface

The repository ships one `nucleus` executable (`nucleus <command>`). `src/flake.nix` defines its single package through `writeNucleusShellApplication` / `mkNucleusPackage`, `nucleusAppsMac` and `nucleusAppsLinux` expose the one `nucleus` attr, and `src/nucleus_check/completions/nucleus-apps.json` carries `["nucleus"]`; checks compare that manifest byte-for-byte.

Add a subcommand inside an existing command package's dispatch under `src/nucleus/` with `pyproject.toml` `nucleus.commands` entry points and `CommandSpec` in `src/nucleus/core/cli.py`, register a new top-level command as a `src/nucleus_<name>/` package with its entry point and `CommandSpec`, or leave non-user-facing work as a plain module or package-owned payload under `src/nucleus_utils/`. Internal code never calls a bare `nucleus-*` PATH command (there is none): use `nucleus.core.command.command_argv`, the package entry module, or the store path `${nucleusApps.nucleus}/bin/nucleus`. A service is never a public command; hidden routes (`apply internal macos <step>`, `apply internal pre/post`, `svc daemon <name>`, `svc daemon watchdog --scope ...`) stay internal and appear only where an operator manual needs the direct form.

Windows: `src/nucleus_windows/app_shim.py` converges the one managed `nucleus.cmd` shim in `%USERPROFILE%\.local\bin` from `nucleus-apps.json` and sweeps legacy `nucleus-*.cmd` shims when enabled; `src/nucleus_windows/entry.py` handles `nucleus apply`, and `src/nucleus_utils/shell/python-handover.ps1` is the checkout handover. `nucleus bootstrap` installs deps only and may call apply after.

Completions: `src/nucleus_check/completions/generate.py` reads `src/nucleus_check/completions/nucleus-cli-spec.json` and writes the zsh completion files and the PowerShell flag inventory in `src/nucleus_utils/shell/profile.ps1.in`. Regenerate every committed completion artifact after a command-surface change and never hand-edit generated files; step 10 and the flake checks fail on drift.

Approved shell/PowerShell exceptions: `scripts/bootstrap.sh`, `scripts/bootstrap.ps1`, `src/nucleus_utils/shell/bootstrap-output.sh`, `src/nucleus_utils/shell/bootstrap-output.ps1`, `src/nucleus_utils/shell/python-handover.ps1`, `src/nucleus_utils/shell/bash-guard.sh`, `src/nucleus_utils/shell/pwsh-guard.ps1`, `src/nucleus_utils/shell/safe-delete-shim.sh`, the four PSSA `.psd1` data files, the minimal startup shims (`src/nucleus_utils/shell/init.zsh`, `src/nucleus_utils/shell/profile.ps1.in`), and the minimal direnv hook (`src/users/default/direnv/direnvrc`). These are the only approved shell and PowerShell payload files; every command runs through `nucleus`.

The VS Code agent host wrapper is system-level, never per-user and never symlinked from `src/users/`; it installs into the SYSTEM root bin from `src/nucleus/posix/agent-host-shell.nix` and `%ProgramData%\nucleus\bin` on Windows, and stays a wrapper file because the VS Code setting consumes a path that cannot pass arguments.

Details: `.agents/skills/nucleus-platform/references/nucleus-apps.md`.

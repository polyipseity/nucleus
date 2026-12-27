---
description: "Use when authoring or editing scripts under scripts/ or a package-owned payload, or PowerShell modules."
name: "Script Authoring"
applyTo: "scripts/**, src/nucleus_utils/**, src/**/*.ps1, src/nucleus_windows/platform/**"
---

# Script authoring

Name scripts for their task with the runtime extension. Application code lives in the `src/nucleus_*/` Python packages. `scripts/apply.py` stays outside `src/` because it must run the checkout's own package, so a `git pull` takes effect before the store-bundled command is rebuilt. It launches `nucleus apply` through locked uv. Approved payload that runs as a file lives inside its owning package: `src/nucleus_utils/shell/` holds the shell and PowerShell guards and shims (`safe-delete-shim.sh`, `bash-guard.sh`, `pwsh-guard.ps1`), the bootstrap output helpers (`bootstrap-output.sh`, `bootstrap-output.ps1`), the checkout handover (`python-handover.ps1`), and the minimal startup shims (`init.zsh`, `profile.ps1.in`); `src/nucleus_utils/configs/` holds shared data and templates (`trust-paths.json` and its schema, `neovim/init.lua`); `src/nucleus_utils/harness/` holds the filter and decision schema (`filters/safe-delete.ts`, `decision-contract.schema.json`). Other helpers are importable modules in their owning `src/nucleus_*/` package. Host-specific scripts live under `src/nucleus_*/host/scripts/` and platform-shared scripts under `src/nucleus_*/platform/scripts/`; host scripts take a platform prefix. Shared names are verb-first `<verb>-<target>.<ext>`.

`scripts/bootstrap.sh` and `bootstrap.ps1` keep capability parity; pins live in `src/bootstrap/bootstrap.posix.env`, `bootstrap.windows.env`, and `bootstrap.check.env`, which `scripts/` symlinks. Keep scripts non-interactive, idempotent, and predictable. No Bash-only features in `.sh` unless documented; full cmdlet names over aliases. Re-check `.github/workflows/ci.yml` and instruction files when a location or behavior changes.

A sourcing script derives `SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"` exactly; never use bare `$(dirname "$0")` in a source line. Symlink-reached scripts under `scripts/` use `dirname -- "$_self"`.

Every directly invocable POSIX script sources `src/nucleus_utils/shell/bash-guard.sh` right after `SCRIPT_DIR` and calls `bash_guard_require <major> <minor> <name>` before newer constructs. `scripts/bootstrap.sh` stays bash 3.2 compatible with a comment explaining why. Sourced libraries add no guard of their own. Every directly invocable PowerShell script dots `src/nucleus_utils/shell/pwsh-guard.ps1` and calls `Assert-NucleusPowerShell -Minimum '7.0'` early (after `param()`); modules, libs, loaders, and shell profiles are exempt.

CLI flags are `--XXX` / `--no-XXX` with bare positive shell variables (`ai_sync`, tested as `"$x" = false`), PowerShell `[switch]$AISync` / `[switch]$NoAISync` called `-AISync` / `-NoAISync`. `.sh`, `.ps1`, `.bat` keep Git mode `100755` (`git update-index --chmod=+x`); `.yml`, `.json`, `.nix`, and the `src/bootstrap/*.env` files stay `100644`, while the `scripts/` symlinks to them stay `120000`. Line endings follow `.editorconfig` and `.gitattributes`. Sort unordered lists alphabetically (packages, aliases, `extraGroups`, experimental features, `case` labels, env blocks); preserve semantic order (`boot.initrd.availableKernelModules`, `imports`, catch-all `*` last); avoid new `nucleus*` Nix identifiers unless disambiguation requires them.

## Privilege gating

A privilege is required only when the operation cannot succeed without it. `src/` and non-user-facing paths hard-error when required; user-facing `scripts/` commands escalate (`sudo`, `RunAs`) and warn-and-skip only when escalation is impossible. Inverse family (`scripts/bootstrap.sh`, `bootstrap.ps1`, `scripts/apply.py`, `src/nucleus_windows/entry.py`) refuses to run elevated; Windows provisioning to `%ProgramData%\nucleus\bin` uses `RunAs` with no fallback. Non-escalatable privileges warn and skip: macOS Full Disk Access, `nucleus apply health-check`, WHPX detection. Missing Jellyfin admin token (`.Policy.IsAdministrator`) is a configuration prerequisite and hard-errors.

Repo-root propagation, runtime-toggle defaults, secret health-check env, and machine age-key registration details live in the script-authoring reference.

Details: `.agents/skills/nucleus-platform/references/script-authoring.md`.

---
description: "Use when adding, updating, or reviewing package installations across hosts (nixpkgs, WinGet, Scoop, cargo-binstall, bun). Enforces user-level-only for all tools and libraries, blocking system-wide installations, and documents shell-level enforcement for system-install-only build tools."
name: "Package Installation Scope"
applyTo: "src/**/*.nix, src/**/*.ps1, src/**/*.py, src/nucleus_windows/host/**/*.yml, scripts/**, src/nucleus_utils/shell/**"
---

# Package installation scope

User-level only. System-wide is limited to system infrastructure: nix-darwin `environment.systemPackages`, the NixOS system config, and the WinGet DSC registry.

| Scope | macOS (nix-darwin) | NixOS | Windows |
| --- | --- | --- | --- |
| System packages | `nixpkgs` via `environment.systemPackages` | `nixpkgs` via NixOS system config | WinGet DSC (`system-packages.dsc.yml`) |
| User CLI tools | `nixpkgs` via `home.packages` | `nixpkgs` via `home.packages` | WinGet DSC + Scoop |
| Global JS packages | `bun install -g` | `bun install -g` | `bun install -g` |
| Prebuilt binaries | N/A | N/A | `cargo-binstall`, Scoop |
| Python tools | `uv tool install` | `uv tool install` | `uv tool install` |

Install form: Python via `uv tool install`, never `pip install --system`. Rust via devShell, then `cargo-binstall`, then `cargo install`, landing in `~/.cargo/bin`. JS via `bun install -g` only, never `npm install -g` (POSIX `agents.nix`, Windows `src/nucleus_windows/setup_bun.py`).

## System-install-only tools

Not for interactive dev use:

| Tool | Installed by | Permitted system use |
| --- | --- | --- |
| `bun` | nixpkgs / `Oven-sh.Bun` | `bun add -g` for global JS system packages |
| `cargo` | via `rustup` stable | `cargo-binstall` / `cargo install` for system Rust binaries |
| `rustup` | `pkgs.rustup` (POSIX) / `Rustlang.Rustup` (Win) | toolchain manager; default `none` |
| `uv` | nixpkgs / WinGet | `uv tool install` for system Python |
| `prek` | nixpkgs | system-wide Git hook manager |
| `python` / `pip` | banned | scoped only under `VIRTUAL_ENV` or `CONDA_PREFIX`; otherwise `uv run`, `uv venv`, `uv tool install`, or a project venv |
| `npm` / `npx` / `node` / `corepack` | banned | all JS via bun |

## Shell-level enforcement

Blocked tools are overridden as shell wrappers and routed through the shared policy in `src/nucleus_utils/shell_startup.py`: managed tools resolve to stable paths or an allowed bundle, Rust tools use the active devShell, and Python runs only with an active `VIRTUAL_ENV` or `CONDA_PREFIX`. Un-scoped `python`/`python3` and `pip`/`pip3`, plus `npm`/`npx`/`node`/`corepack`, fail with an actionable `shell integration:` diagnostic. The pip diagnostic states only the `VIRTUAL_ENV`/`CONDA_PREFIX` allowance and makes no devShell claim.

- POSIX zsh: one-line wrappers in `src/nucleus_utils/shell/init.zsh` delegate to `nucleus utils shell zsh-run-command` in `src/nucleus_utils/shell_startup.py`.
- PowerShell: `src/nucleus_utils/shell/profile.ps1.in` (shared, consumed by `pwsh.nix` on POSIX and `src/nucleus_windows/shell_profile.py` on Windows).

`DIRENV_DIR` pass-through is required in every wrapper that could otherwise hide the active environment. Not blocked: `cargo-binstall`, `cargo-cache`, `rustup`, `ruff`, `ty`. Policy and direct-execution rules: `.agents/skills/nucleus-platform/references/shell-execution-policy.md`.

PATH goes through `home.sessionPath` (→ `~/.zshenv`), not `initContent`, so it survives direnv deactivation.

To change the blocked set: edit `src/nucleus_utils/shell_startup.py`, the zsh trampoline list in `src/nucleus_utils/shell/init.zsh`, and the matching block in `src/nucleus_utils/shell/profile.ps1.in`, update this file, and add devShell tools to `devShells.default` in `src/flake.nix`.

## Managed package classification

Declared once in `managedPackages` in `src/nucleus/core/default.nix`, alphabetically by name. `category: "cli"` installs from nixpkgs; `"gui"` means a Homebrew cask on macOS and nixpkgs on NixOS, so an app shipping a GUI component is `"gui"`.

`platforms` gates the `nixpkgs` and `homebrew` carriers and never filters a WinGet id: it applies only to entries that carry one of those blocks, so a Windows-only package carries `category` plus `winget`, with no carrier block, no `platforms` field, and a one-line `# WinGet-only:` comment. `core/default.nix` derives `missingNixPackageAttrs` from the `nixpkgs` attribute of the entries that carry one, so an attribute missing for the current platform fails the registry assertion instead of disappearing from the build.

No entry may repeat a package that `managedPackages` already provides: `test_nixos_desktop_has_no_registry_duplicates` in `tests/src/nucleus/core/package-parity-tests.nix` fails when `src/nucleus_nixos/host/desktop.nix` installs a registry package.

An entry whose bare `nixpkgs` attr is not the derivation to deploy carries `nixpkgsPackage`, with `nixpkgs` still required as the availability probe. Never contribute a second derivation for the same binary: `buildEnv` collides on it, nix-darwin's `system-path` keeps the first, and Home Manager's `home-manager-path` refuses to build, so replace the entry instead (`pass` deploys `pkgs.pass.withExtensions (extensions: [ extensions.pass-otp ])`).

Dropping a tap-qualified Homebrew formula leaves its tap to outlive it: nix-homebrew untaps undeclared taps before `brew bundle --zap` cleanup, which then aborts activation on an orphaned formula after the profile already moved. Uninstall the formula on every MacBook before the commit that drops the tap; no migration shim belongs in the repo.

## Violations

| Pattern | Fix |
| --- | --- |
| `sudo bun install -g` | Remove `sudo` |
| `pip install --system` | `uv tool install`, `uv pip install`, or an active venv |
| `npm install -g` / `npx` (unmanaged) | `bun install -g` / `bun x` |
| Installing to `/usr/local/bin` | User-level tool dirs |
| `cargo install` in provisioning code | devShell or `cargo-binstall` |
| `Install-Module -Scope Machine` | `-Scope CurrentUser` |

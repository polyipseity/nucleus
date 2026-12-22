# Nucleus

Declarative cross-host provisioning for macOS, NixOS and Windows. Host configs live in this repository.

All operations run through one `nucleus` executable. It dispatches to a Python package per command and shares core code in `src/nucleus/`.

## Commands

Each command is one subcommand of `nucleus` and runs on macOS, NixOS and Windows.

| Command | Owner |
| --- | --- |
| `nucleus ai` | `src/nucleus_ai/` |
| `nucleus apply` | `src/nucleus_apply/` |
| `nucleus bootstrap` | `src/nucleus_bootstrap/` |
| `nucleus check` | `src/nucleus_check/` |
| `nucleus cloud` | `src/nucleus_cloud/` |
| `nucleus config` | `src/nucleus_config/` |
| `nucleus gc` | `src/nucleus_gc/` |
| `nucleus logs` | `src/nucleus_logs/` |
| `nucleus packages` | `src/nucleus_packages/` |
| `nucleus svc` | `src/nucleus_svc/` |
| `nucleus test` | `src/nucleus_test/` |
| `nucleus update` | `src/nucleus_update/` |
| `nucleus utils` | `src/nucleus_utils/` |
| `nucleus vm` | `src/nucleus_vm/` |

Global flags come before the command. Every token after the command belongs to the command, and an undeclared flag is a usage error with exit code 2.

`nucleus apply` deploys the current host configuration. On macOS and NixOS run `nix run ./src#nucleus -- apply`; on Windows run `nucleus apply`. In a checkout, `scripts/apply.py` runs `nucleus apply` through locked uv.

The `nucleus check` command runs repository checks and collects every failure unless `--fail-fast` is passed. `nucleus test` runs repository tests and stops at the first failure unless `--no-fail-fast` is passed. `nucleus svc` manages services, which are persistent daemons by default; the firing policy lives in `.agents/skills/nucleus-service/references/service-firing-policy.md`.

`nucleus bootstrap` installs Nix and the base dependencies only and never depends on apply. After dependencies exist, `--apply` makes it run apply. The checkout entry points `scripts/bootstrap.sh` and `scripts/bootstrap.ps1` hand over to `src/nucleus_bootstrap/` as soon as an interpreter is available. Tool pins live in `scripts/bootstrap.posix.env`, `scripts/bootstrap.windows.env` and `scripts/bootstrap.check.env`.

A command that needs another nucleus command runs it through `command_argv` in `src/nucleus/core/command.py`. That starts the same interpreter with the checkout's `src` on `sys.path`. The child keeps the parent's streams and reports its own exit status, so output still streams and failures stay loud. Do not use a shell wrapper for this.

## Repository layout

`src/` is the Nix flake root. It holds the host configs for MacBook (nix-darwin), NixOS and Windows (WinGet DSC).

| Path | Role |
| --- | --- |
| `src/flake.nix`, `src/flake.lock` | Flake entry, packages, the `nucleus` app and host configurations |
| `src/nucleus/` | Shared core, Nix plumbing (`home.nix`, `core/default.nix`, `environment/`, `posix/`, `config/`, `users/`) and command entry points |
| `src/nucleus_*/` | One package per `nucleus <command>`, plus host and domain packages |
| `src/nucleus_macos/`, `src/nucleus_nixos/`, `src/nucleus_windows/` | Per-host packages; `host/` carries host deployment and manuals, and `platform/` carries shared Home Manager modules, activation scripts and platform payloads |
| `src/nucleus_vm/` | VM manifests, templates and per-platform artifact directories |
| `src/users/` | Per-user overlays and the user registry |
| `src/lockfiles/` | Non-flake lockfiles; `flake.lock` stays beside `flake.nix` |
| `src/secrets/` | Repo-level SOPS YAML |
| `scripts/` | Bootstrap pair, tool pins, `apply.py`, PSScriptAnalyzer settings and `prek-hooks.py` |
| `tests/` | `tests/src/` mirrors `src/` literally for Python and Nix tests; the root holds shared helpers, `tests/fixtures/` and cross-repo meta-tests |

Hosts are `MacBook`, `NixOS` and `Windows`. Platform keys are `macOS`, `NixOS` and `Windows`, recorded in `src/nucleus/config/host-platform-registry.json`.

Domain packages own their Nix modules and configs: `src/nucleus_ai/`, `src/nucleus_cloud/`, `src/nucleus_gc/`, `src/nucleus_integrations/`, `src/nucleus_packages/`, `src/nucleus_svc/`, `src/nucleus_utils/` and `src/nucleus_vm/`. macOS-only modules live in `src/nucleus_macos/platform/`. Machine-wide app config belongs in `src/nucleus_*/configs/` and `src/nucleus/config/`; per-user homedir config belongs under `src/users/`.

MacBook and NixOS keep `.nix` modules, `activation.nix` and `MANUAL.md` under their `host/` directories; `MANUAL.md` covers steps that cannot be automated. Windows uses DSC YAML under `src/nucleus_windows/host/system/` and `src/nucleus_windows/host/user/`, platform payloads under `src/nucleus_windows/platform/`, and Python code in `src/nucleus_windows/`.

Command logic is Python. `src/flake.nix` builds one package and exposes one `nucleus` flake app, so every command runs the same Python on all hosts. Commands register through `pyproject.toml` `nucleus.commands` entry points and `COMMAND_FLAGS` in `src/nucleus/core/flags.py`. `src/nucleus_check/completions/nucleus-apps.json` holds the single command manifest `["nucleus"]`; `packages.nucleus-apps` builds it and checks compare it byte for byte.

### Scripts directory

`scripts/` stays nearly empty by design. It holds the bootstrap pair, the payload bootstrap needs before a checkout can run Python, two analyzer settings files and the pre-commit hook helper. `apply.py` is the Python launcher for the live checkout, and it runs `nucleus apply` through locked uv.

| File | Why it is here |
| --- | --- |
| `bootstrap.sh` | Bootstraps a machine that has no Nix and no managed interpreter yet. |
| `bootstrap.ps1` | The Windows bootstrap entry point. |
| `bootstrap.posix.env` | POSIX tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.windows.env` | Windows tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.check.env` | Shared check-only tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `apply.py` | The Python launcher for the live checkout that runs `nucleus apply` through locked uv. |
| `check-PSScriptAnalyzerSettings.psd1` | Settings consumed by `nucleus check pwsh`. |
| `test-PSScriptAnalyzerSettings.psd1` | Settings consumed by the test runner's lint step. |
| `prek-hooks.py` | Pre-commit hook helper. |

### Package payload

Package-owned payload that runs as a file lives under `src/nucleus_utils/`. Nix startup runs those files, as do launchd or systemd units and the harness bridge; the bootstrap and the live checkout launcher use the flat `scripts/` directory. `shell/` holds the shims, shell profile templates and guards; `configs/` holds shared data and templates; `harness/` holds the bridge filter and schema. Everything a command can import is a Python package in `src/nucleus_*/`, such as the generator for shell completions at `src/nucleus_check/completions/generate.py`. Naming rules are in `.agents/instructions/script-authoring.instructions.md`.

## Users registry

Per-user settings for home directories and the user registry live in `src/users/`. `src/users/default/` is the shared template, and each real user has a sibling directory with overrides. Registry domains live in `src/users/default/*.json` with a co-located schema; per-user files point at `"$schema": "../default/<domain>.schema.json"`. Registry assembly uses `src/nucleus/users/registry.nix` and `nucleus.core.users`. The rules for where config lives, overlay selectors and loader entry points are in [user config rules](.agents/instructions/user-config-placement.instructions.md) and [app config policy](.agents/instructions/app-config-policy.instructions.md).

An effective user payload is `src/users/default/<domain>.json` deep-merged with `src/users/<username>/<domain>.json` through `lib.recursiveUpdate`. The user file wins, and arrays replace wholesale by design.

`jellyfin.json` follows the same per-user deep merge. The default file is empty (`accounts: []`, `libraries: []`) but still takes part in the merge. Jellyfin sync on the host works differently: `src/nucleus_apply/jellyfin.py` on POSIX and `src/nucleus_windows/apply.py` on Windows union every user's merged `accounts` and `libraries` into one shared Jellyfin server. Accounts match existing server users by exact username, and libraries collapse case-insensitive duplicate names to the first declaration. Both hosts use the same API client in `src/nucleus_apply/jellyfin_accounts.py` and `src/nucleus_apply/jellyfin_libraries.py`.

## Directory roots

Nucleus owns at most two native roots per host: one USER root and one SYSTEM root. Both are fully native for the OS. Every user also gets `~/.nucleus` (`%USERPROFILE%\.nucleus`) as a single hub. User-intended directories (`clouds`, `dev`, `virtual machines`, `Pictures/wallpapers`, `Downloads`) are excluded and stay as they are.

Hard rule: nucleus code references only root paths (`<root>/logs`, `<root>/state`, `<root>/config`, `<root>/run`, `<root>/caddy`). Conventional locations such as `/var/log/nucleus`, `~/Library/Logs/nucleus`, `/run/nucleus` and `~/.local/state/nucleus` are reached only through root to conventional symlinks created during host startup. Systemd `StateDirectory`, `LogsDirectory` and `RuntimeDirectory` are the other supported route. Conventional locations never appear in service runtime code. Symlinks point one way: `~/.nucleus` to roots, and roots to conventional targets, never reversed. `~/.nucleus` is never a data root, and services never write there.

```text
macOS
  ~/.nucleus/user    -> ~/Library/Application Support/nucleus
  ~/.nucleus/system  -> /Library/Application Support/nucleus
  ~/Library/Application Support/nucleus/   (USER root)
    logs/   -> ~/Library/Logs/nucleus
    state/  -> ~/Library/State/nucleus
  /Library/Application Support/nucleus/    (SYSTEM root)
    logs/   -> /var/log/nucleus

NixOS
  ~/.nucleus/user    -> ~/.local/share/nucleus
  ~/.nucleus/system  -> /var/lib/nucleus
  ~/.local/share/nucleus/   (USER root)
    logs/   -> ~/.local/state/nucleus/log
  /var/lib/nucleus/         (SYSTEM root)
    logs/   -> /var/log/nucleus
    run/    -> /run/nucleus

Windows
  %USERPROFILE%\.nucleus\user    -> %LOCALAPPDATA%\nucleus
  %USERPROFILE%\.nucleus\system  -> %ProgramData%\nucleus
  %LOCALAPPDATA%\nucleus\         (USER root: LocalAppData is already conventional)
  %ProgramData%\nucleus\          (SYSTEM root: ProgramData is already conventional)
```

Accepted exceptions are not nucleus roots and stay unchanged:

| Path | Why it is accepted |
| --- | --- |
| `/usr/local/*` | Impure Homebrew, fuse-t and battery paths. |
| `/nix` | OS `synthetic.conf`. |
| `%USERPROFILE%\.agents` | Standard agent-tool path. |
| `/run/secrets` | sops-nix default. |
| `C:\ProgramData\ssh` | OS-owned path. |
| Scheduled-task registry and HKLM/HKCU env vars | OS-owned variables. |
| `/etc/nucleus/bin` | nvim two-mechanism path. |

## Skills and agents

[AGENTS.md](AGENTS.md) holds project conventions. File rules live in `.agents/instructions/*.instructions.md`, workflows in `.agents/prompts/*.prompt.md`, project skills in `.agents/skills/<skill>/`, and user skills in `src/users/default/agents/skills/<skill>/`. The user agent tree overlays to writable `~/.agents/` with per-subdirectory symlinks.

- [File rules](.agents/instructions/)
- [Workflows](.agents/prompts/)
- [Project skills](.agents/skills/)
- [User skills](src/users/default/agents/skills/)

## Working locally

Run tools and tests from the repository root through locked uv. On a new machine, run `scripts/bootstrap.sh` on POSIX or `scripts/bootstrap.ps1` on Windows first. Never create or resync `.venv`; use `uv run --locked`.

```bash
env -u VIRTUAL_ENV uv run --locked ruff check .
env -u VIRTUAL_ENV uv run --locked ruff format --check .
env -u VIRTUAL_ENV uv run --locked ty check
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked pytest -q --no-cov
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked nucleus check --no-fail-fast
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked nucleus test --no-fail-fast
```

Pre-commit hooks are declared in `prek.toml` and run through `prek`. `prek install` installs the hooks, and the repository hook helper is `scripts/prek-hooks.py`.

# Nucleus

Declarative cross-host provisioning for macOS, NixOS and Windows. Host configs live in this repository.

Everything runs through one executable, `nucleus`. It sends each command to its own Python package and shares core code in `src/nucleus/`.

## Commands

Each `nucleus` subcommand runs on macOS, NixOS and Windows.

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

Put global flags before the command. Every token after the command belongs to it. An undeclared flag is a usage error; the command exits with code 2.

`--non-interactive`, or `NUCLEUS_NONINTERACTIVE=1` for child processes, forbids privilege prompts for that invocation. Apply and bootstrap use one sudo session through a controlling terminal; svc and gc start one only when an operation needs system privilege. Strict, console-less, background, activation, scheduled, and nested callers never prompt and fail clearly without a cached sudo ticket. On Windows, apply raises UAC only from an interactive console without strict mode; `nucleus bootstrap` refuses Administrator sessions except `--force-admin`; `--params-json` convergence requires Administrator. The checkout launchers `scripts/apply.py`, `scripts/bootstrap.sh`, and `scripts/bootstrap.ps1` accept the same leading flag, list it in their help, and reject a misplaced occurrence as a usage error. Rules: `.agents/skills/nucleus-policy/references/privilege-policy.md`.

Provisioned zsh and PowerShell wrappers evaluate policy only for commands that have one, then hand off directly with immediate `os.execve`, so the controlling terminal, signals, and exit status pass through unchanged. Hooks stay silent on success; integration diagnostics and visible changes print the `nucleus:` owner token ahead of the integration display name (`shell integration`, `iCloud`, `completions`, `git hook installation`) and append matching plain log lines, while plain log lines and nucleus command labels omit that token. Python and pip run only with `VIRTUAL_ENV` or `CONDA_PREFIX`; outside a venv, use `uv run`, `uv venv`, or `uv tool install`. Rules: `.agents/skills/nucleus-platform/references/shell-execution-policy.md` and `.agents/skills/nucleus-policy/references/activity-logs.md`.

`nucleus apply` deploys the current host configuration. In a checkout, run `uv run --locked scripts/apply.py`: it dispatches the host-correct apply through locked `uv`. The installed command is the same flow on every host.

`nucleus apply` is concise by default: phase and step result lines, warnings, errors, and one failure summary. `--verbose` streams every phase, `--verbose=<phase>[,<phase>...]` streams only named phases (`pre-apply`, `apply`, `post-apply`, `manual`; `health` for `health-check`), and every run writes one log under the USER log root. Activity logs are flat in `<root>/logs`: `shell-iCloud`, `shell-completions`, and `shell-git-hook-installation` write plain `.log` and structured `.events.log` files, `shell-shell` is plain only, and `harness.events.log` is structured only. `nucleus logs` owns reading, rotation, and expiry for both shapes; identities, line format, schemas, and visibility rules live in `.agents/skills/nucleus-policy/references/activity-logs.md`. Space thresholds come from `src/nucleus/space-policy.json` (16 GB apply floor, 64 GB Nix target); `--min-free-bytes 0` disables only the disk-space check.

`nucleus check` runs repository checks and collects every failure unless you pass `--fail-fast`. `nucleus test` is the repository test command (`repo test`). It runs every step, including `pytest`, and stops at the first failure unless you pass `--no-fail-fast`. `nucleus svc` manages services, which are persistent daemons by default. The service firing policy lives in `.agents/skills/nucleus-service/references/service-firing-policy.md`.

`nucleus bootstrap` converges the pinned dependencies only and never depends on apply and writes no run log. It is concise by default with dependency status lines, warnings, and errors; `--verbose` streams child output while bootstrapping. A hidden child failure prints a bounded tail of the last 20 lines and 4096 bytes prefixed with the bootstrap label, followed by the `run again with --verbose for full output` hint. `nucleus bootstrap apply` converges them, then hands off to `scripts/apply.py`, and every token after `apply` belongs to it. The checkout entry points `scripts/bootstrap.sh` and `scripts/bootstrap.ps1` ensure the pinned `uv` and hand over to `src/nucleus_bootstrap/` as soon as it is ready; their pre-uv installer output is hidden unless `--verbose` appears before `apply`, and failures show the same bounded tail and hint without writing a bootstrap log. Tool pins live in `src/bootstrap/bootstrap.posix.env`, `bootstrap.windows.env`, and `bootstrap.check.env`, which `scripts/` symlinks.

A command that calls another nucleus command uses `command_argv` in `src/nucleus/core/command.py`. That starts the same interpreter with the checkout's `src` on `sys.path`. The child process keeps the parent's streams and reports its own exit status, so output still streams and failures stay loud. Do not use a shell wrapper for this.

## Repository layout

`src/` is the Nix flake root. It holds host configs for the MacBook (nix-darwin), NixOS and Windows (WinGet DSC).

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
| `scripts/` | Bootstrap pair, tool pins, `apply.py`, PSScriptAnalyzer settings and `prek_hooks.py` |
| `tests/` | `tests/src/` mirrors `src/` literally for Python, Nix and TypeScript tests and `tests/scripts/` mirrors `scripts/`; the root holds shared helpers, `tests/fixtures/` and cross-repo meta-tests |

Hosts are `MacBook`, `NixOS` and `Windows`. Platform keys are `macOS`, `NixOS` and `Windows`, recorded in `src/nucleus/config/host-platform-registry.json`.

Domain packages own their Nix modules and configs: `src/nucleus_ai/`, `src/nucleus_cloud/`, `src/nucleus_gc/`, `src/nucleus_integrations/`, `src/nucleus_packages/`, `src/nucleus_svc/`, `src/nucleus_utils/` and `src/nucleus_vm/`. macOS-only modules live in `src/nucleus_macos/platform/`. Machine-wide app config goes in `src/nucleus_*/configs/` and `src/nucleus/config/`; per-user homedir config goes under `src/users/`.

MacBook and NixOS keep `.nix` modules, `activation.nix` and `MANUAL.md` in their `host/` directories. `MANUAL.md` covers steps that cannot be automated. Windows keeps DSC YAML in `src/nucleus_windows/host/system/` and `src/nucleus_windows/host/user/`, platform payloads in `src/nucleus_windows/platform/`, and Python code in `src/nucleus_windows/`.

Command logic is Python. `src/flake.nix` builds one package and exposes one `nucleus` flake app, so every command runs the same Python on every host. Commands register through `nucleus.commands` entry points in `pyproject.toml` and declare `CommandSpec` in `src/nucleus/core/cli.py`. `src/nucleus_check/completions/nucleus-apps.json` holds the single command manifest `["nucleus"]`. `packages.nucleus-apps` builds it, and checks compare it byte for byte.

### Scripts directory

`scripts/` stays nearly empty by design. It holds the bootstrap pair, the payload that bootstrap needs before a checkout can run Python, two analyzer settings files, and the pre-commit hook helper. `apply.py` is the launcher a checkout hands apply to; it dispatches the host-correct apply through locked `uv`.

| File | Why it is here |
| --- | --- |
| `bootstrap.sh` | Ensures the pinned `uv`, then hands the checkout to `nucleus bootstrap`. |
| `bootstrap.ps1` | The same handover on Windows, under stock PowerShell 5.1. |
| `bootstrap.posix.env` | Symlink to the POSIX pins in `src/bootstrap/`, which are read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.windows.env` | Symlink to the Windows pins in `src/bootstrap/`, which are read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.check.env` | Symlink to the shared check-only pins in `src/bootstrap/`, which are read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `apply.py` | The launcher a checkout hands apply to; it dispatches the host-correct apply through locked `uv`. |
| `check-PSScriptAnalyzerSettings.psd1` | Settings consumed by `nucleus check pwsh`. |
| `test-PSScriptAnalyzerSettings.psd1` | Settings consumed by the test runner's lint step. |
| `prek_hooks.py` | Pre-commit hook helper. |

### Package payload

Package-owned payload that runs as a file lives under `src/nucleus_utils/`. Nix startup runs those files, as do launchd or systemd units and the harness bridge. The bootstrap and the live checkout launcher use the flat `scripts/` directory. `shell/` holds shims, shell profile templates and guards. `configs/` holds shared data and templates. `harness/` holds the bridge filter and schema. Everything a command can import is a Python package in `src/nucleus_*/`, such as the shell completion generator at `src/nucleus_check/completions/generate.py`. Naming rules live in `.agents/instructions/script-authoring.instructions.md`.

## Users registry

Per-user settings for home directories and the user registry live in `src/users/`. `src/users/default/` is the shared template, and each real user has a sibling directory with overrides. Registry domains live in `src/users/default/*.json` with a co-located schema. Per-user files point at `"$schema": "../default/<domain>.schema.json"`. Registry assembly uses `src/nucleus/users/registry.nix` and `nucleus.core.users`. See [user config rules](.agents/instructions/user-config-placement.instructions.md) and [app config policy](.agents/instructions/app-config-policy.instructions.md) for where config lives, overlay selectors and loader entry points.

An effective user payload is `src/users/default/<domain>.json` deep-merged with `src/users/<username>/<domain>.json` through `lib.recursiveUpdate`. The user file wins, and arrays replace wholesale by design.

`jellyfin.json` follows the same per-user deep merge. Its default file is empty (`accounts: []`, `libraries: []`) but still takes part in the merge. Jellyfin sync on the host works differently: `src/nucleus_apply/jellyfin.py` on POSIX and `src/nucleus_windows/apply.py` on Windows union every user's merged `accounts` and `libraries` into one shared Jellyfin server. Accounts match existing server users by exact username. Library names that differ only by case collapse to the first one declared. Both hosts use the same API client in `src/nucleus_apply/jellyfin_accounts.py` and `src/nucleus_apply/jellyfin_libraries.py`.

## Directory roots

Nucleus owns at most two native roots per host: one USER root and one SYSTEM root. Both are fully native to the OS. Every user also gets `~/.nucleus` (`%USERPROFILE%\.nucleus`) as a single hub. User-intended directories (`clouds`, `dev`, `virtual machines`, `Pictures/wallpapers`, `Downloads`) are excluded and stay as they are.

Hard rule: nucleus code references only root paths (`<root>/logs`, `<root>/state`, `<root>/config`, `<root>/run`, `<root>/caddy`). Conventional locations such as `/var/log/nucleus`, `~/Library/Logs/nucleus`, `/run/nucleus` and `~/.local/state/nucleus` are reached only through symlinks from roots to conventional paths created during host startup. Systemd's `StateDirectory`, `LogsDirectory` and `RuntimeDirectory` are the other supported route. Conventional locations never appear in service runtime code. Symlinks point one way: `~/.nucleus` to roots, and roots to conventional targets, never reversed. `~/.nucleus` is never a data root, and services never write there.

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

[AGENTS.md](AGENTS.md) holds project conventions. File rules live in `.agents/instructions/*.instructions.md`, workflows in `.agents/prompts/*.prompt.md`, project skills in `.agents/skills/<skill>/`, and user skills in `src/users/default/agents/skills/<skill>/`. The user agent tree overlays the writable `~/.agents/` directory, with one symlink per subdirectory.

- [File rules](.agents/instructions/)
- [Workflows](.agents/prompts/)
- [Project skills](.agents/skills/)
- [User skills](src/users/default/agents/skills/)

## Working locally

Run tools and tests from the repository root using locked `uv`. On a new machine, first run `scripts/bootstrap.sh` on POSIX or `scripts/bootstrap.ps1` on Windows. Never create or resync `.venv`; use `uv run --locked`. In the block below, `nucleus test` is the repository test and `pytest` is its `pytest` step. The direct `uv run --locked pytest` line runs only the Python suite and is not the repository test; use `uv run --locked pytest <path>` for focused iteration.

```bash
env -u VIRTUAL_ENV uv run --locked ruff check .
env -u VIRTUAL_ENV uv run --locked ruff format --check .
env -u VIRTUAL_ENV uv run --locked ty check
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked pytest -q --no-cov
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked nucleus check --no-fail-fast
env -u NIX_CONFIG -u VIRTUAL_ENV uv run --locked nucleus test --no-fail-fast
```

Pre-commit hooks are declared in `prek.toml` and run through `prek`. Run `prek install` to install the hooks. The repository hook helper is `scripts/prek_hooks.py`.

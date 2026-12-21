# Scripts

This directory is nearly empty by design. One `nucleus` executable runs every command as a Python package under `src/`. What remains here is the bootstrap pair, the payload bootstrap needs before a checkout can run Python, two analyzer settings files, and the pre-commit hook helper. `apply.py` is the Python launcher for the live checkout; it runs `nucleus apply` through locked uv.

## What is here

| File | Why it is here |
|------|----------------|
| `bootstrap.sh` | Bootstraps a machine that has no Nix and no managed interpreter yet. |
| `bootstrap.ps1` | The Windows bootstrap entry point. |
| `bootstrap.posix.env` | POSIX tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.windows.env` | Windows tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `bootstrap.check.env` | Shared check-only tool version pins read by `src/nucleus_bootstrap/` and `src/flake.nix`. A data file, not an entry point. |
| `apply.py` | The Python launcher for the live checkout that runs `nucleus apply` through locked uv. |
| `check-PSScriptAnalyzerSettings.psd1` | Settings consumed by `nucleus check pwsh`. |
| `test-PSScriptAnalyzerSettings.psd1` | Settings consumed by the test runner's lint step. |
| `prek-hooks.py` | Pre-commit hook helper. |

## Commands

Every command below is one subcommand of the single `nucleus` executable and runs on macOS, NixOS, and Windows.

| Command | Owner |
|---------|-------|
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

`nucleus bootstrap` installs Nix and the base dependencies, and the checkout entry points `scripts/bootstrap.sh` and `scripts/bootstrap.ps1` hand over to `src/nucleus_bootstrap/` as soon as an interpreter is available.

## Delegating to another command

A command that needs a second nucleus command runs it through
`src/nucleus/core/command.py::command_argv`, which launches the same interpreter
with the checkout's `src` on `sys.path`. The child keeps the parent's streams and
reports its own exit status, so a delegation still streams and still fails loudly.
Do not reach for a shell wrapper to do this.

## vs package payload

| | `scripts/` (here) | package-owned payload |
|--|-------------------|-----------------------|
| Who runs it | A machine being bootstrapped, and the live checkout launcher | Nix activation, launchd/systemd units, the harness bridge |
| Layout | Flat at repo root | Grouped by the owning package under `src/nucleus_utils/` |

Payload that runs as a file lives inside its owning package under `src/nucleus_utils/`:
`shell/` holds the shims, shell profile templates, and guards; `configs/` holds shared
data and templates; `harness/` holds the harness-bridge filter and decision schema.
Everything a command can import is a Python package in `src/nucleus_*/`, for example
the completion generator at `src/nucleus_check/completions/generate.py`.

## Cross-links

- Declarative tree: [src/README.md](../src/README.md)
- User config merge rules: [src/users/README.md](../src/users/README.md)
- Apply flows: [README.md](../README.md)

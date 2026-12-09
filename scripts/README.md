# Scripts

This directory is nearly empty by design. Every user-facing `nucleus-*` command is a
Python package under `src/`, and the flake builds it as `nucleus-<name>`. What remains
here is bootstrap, payload that bootstrap installs before a checkout can run Python,
and two analyzer settings files.

## What is here

| File | Why it is not Python |
|------|----------------------|
| `bootstrap.sh` | Bootstraps a machine that has no Nix and no managed interpreter yet. |
| `bootstrap.ps1` | The Windows twin of `bootstrap.sh`. |
| `bootstrap-versions.env` | Tool version pins read by both bootstrap files. A data file, not an entry point. |
| `apply.sh` | The POSIX entry point `nucleus-apply` wraps. |
| `camilladsp-heartbeat.sh` | Service payload named by a `scriptName` in the Nix service tree. |
| `check-PSScriptAnalyzerSettings.psd1` | Settings consumed by `nucleus check pwsh`. |
| `test-PSScriptAnalyzerSettings.psd1` | Settings consumed by the test runner's lint step. |
| `prek-hooks.py` | Pre-commit hook helper. |

## `nucleus-*` commands

Every command below is one Python package that runs on macOS, NixOS, and Windows
alike. No command needs a per-platform twin.

| App | Owner |
|-----|-------|
| `nucleus-ai` | `src/nucleus_ai/` |
| `nucleus-apply` | `src/nucleus_apply/` |
| `nucleus-bootstrap` | `src/nucleus_bootstrap/` |
| `nucleus-check` | `src/nucleus_check/` |
| `nucleus-cloud` | `src/nucleus_cloud/` |
| `nucleus-config` | `src/nucleus_config/` |
| `nucleus-gc` | `src/nucleus_gc/` |
| `nucleus-logs` | `src/nucleus_logs/` |
| `nucleus-packages` | `src/nucleus_packages/` |
| `nucleus-svc` | `src/nucleus_svc/` |
| `nucleus-test` | `src/nucleus_test/` |
| `nucleus-update` | `src/nucleus_update/` |
| `nucleus-utils` | `src/nucleus_utils/` |
| `nucleus-vm` | `src/nucleus_vm/` |

`nucleus-bootstrap` is the one command whose first step cannot be Python, because it
is what installs the interpreter. It hands over to `src/nucleus_bootstrap/` as soon
as that is possible.

## Delegating to another command

A command that needs a second nucleus command runs it through
`src/nucleus/core/command.py::command_argv`, which launches the same interpreter
with the checkout's `src` on `sys.path`. The child keeps the parent's streams and
reports its own exit status, so a delegation still streams and still fails loudly.
Do not reach for a shell wrapper to do this.

## vs `src/scripts/`

| | `scripts/` (here) | `src/scripts/` |
|--|-------------------|----------------|
| Who runs it | A machine that is being bootstrapped, and `nucleus-apply` | Nix activation, systemd/launchd, internal callers |
| Layout | Flat at repo root | Subdirs by domain (`services/`, `lib/`, `checks/`, …) |

Payload that activation or a long-running service needs lives under `src/scripts/`.
Dev tooling that is not a user-facing command also lives there, for example the
completion generators in `src/scripts/completions/`.

## Cross-links

- Declarative tree: [src/README.md](../src/README.md)
- User config merge rules: [src/users/README.md](../src/users/README.md)
- Apply flows: [README.md](../README.md)

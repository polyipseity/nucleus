# Scripts

This directory holds the user-facing `nucleus-*` command entry points. Each app is either a paired `.sh` (POSIX) and `.ps1` (Windows) entry point kept in lockstep or one Python package under `src/`. A ported app keeps its `.ps1` only where Windows still needs a PowerShell implementation; where the port covers Windows, the `.ps1` is a handover shim that runs the same Python package as the `.sh`. The only files here that are not app entry points are non-app resource/config files and this README.

## Cross-platform parity

Each shell-backed nucleus app ships both a `.sh` and a `.ps1` twin. The `.sh` runs on POSIX hosts (macOS, NixOS); the `.ps1` runs on Windows. The two are maintained in lockstep so the same command surface exists on every platform. A ported command is one Python package that runs on all three. The exceptions are non-app resource/config files: `bootstrap-versions.env` (shared tool version pins for bootstrap), the `*.PSScriptAnalyzerSettings.psd1` settings files (consumed by `check pwsh`), and `prek-hooks.py` (pre-commit hook helper).

## `nucleus-*` commands

The flake wraps each paired `.sh` / `.ps1` pair as `nucleus-<name>` (for example `nucleus-svc` → `scripts/svc.sh` + `scripts/svc.ps1`). The one exception is `nucleus-apply`: its POSIX entry point lives at `src/scripts/apply.sh`, with its Windows twin at `scripts/apply.ps1`. `nucleus-cloud`, `nucleus-gc`, and `nucleus-utils` are ported Python commands under `src/`; `nucleus-cloud` and `nucleus-gc` keep no Windows `.ps1` and run their Python package on Windows, while `nucleus-utils` groups user utilities such as `optimize-pdf` and `strip-metadata`.

| App | POSIX | Windows |
|-----|-------|---------|
| `nucleus-ai` | `scripts/ai.sh` | `scripts/ai.ps1` |
| `nucleus-apply` | `src/scripts/apply.sh` | `scripts/apply.ps1` |
| `nucleus-bootstrap` | `scripts/bootstrap.sh` | `scripts/bootstrap.ps1` |
| `nucleus-check` | `src/nucleus_check/` | `src/nucleus_check/` |
| `nucleus-cloud` | `scripts/cloud.sh` | `src/nucleus_cloud/` |
| `nucleus-config` | `scripts/config.sh` | `scripts/config.ps1` |
| `nucleus-gc` | `scripts/gc.sh` | `src/nucleus_gc/` |
| `nucleus-utils` | `src/nucleus_utils/` | `src/nucleus_utils/` |
| `nucleus-svc` | `scripts/svc.sh` | `scripts/svc.ps1` |
| `nucleus-test` | `src/nucleus_test/` | `scripts/test.ps1` |
| `nucleus-update` | `scripts/update.sh` | `src/nucleus_update/` |
| `nucleus-vm` | `scripts/vm.sh` | `scripts/vm.ps1` |

Wrappers bundle both trees so commands work from a dev checkout or an installed profile.

## Orchestrators

`test.sh` / `test.ps1` are thin drivers for the ported `src/nucleus_test/` command, which loads the framework from `src/scripts/tests/` and auto-discovers steps. `check` is a ported Python command under `src/nucleus_check/`, and the PowerShell lint path (`check pwsh`) it runs lives at `src/scripts/checks/check-pwsh.ps1`.

Most shell scripts here source `src/scripts/lib/lib.sh` for `derive_repo_root`, usage helpers, and host detection (`resolve_nucleus_host`).

## vs `src/scripts/`

| | `scripts/` (here) | `src/scripts/` |
|--|-------------------|----------------|
| Who runs it | You, CI, post-apply hooks | Nix activation, systemd/launchd, internal callers |
| Layout | Flat at repo root | Subdirs by domain (`services/`, `lib/`, `checks/`, …) |

If a script becomes part of activation or a long-running service, it usually moves under `src/scripts/`. Internal dev tooling that is not a user-facing `nucleus-*` command also lives under `src/scripts/` (e.g. the completion generators in `src/scripts/completions/`).

## Cross-links

- Declarative tree: [src/README.md](../src/README.md)
- User config merge rules: [src/users/README.md](../src/users/README.md)
- Apply flows: [README.md](../README.md)

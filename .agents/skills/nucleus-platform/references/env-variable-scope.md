---
description: "Use when configuring environment variables across hosts. Default scope is all-process; narrower scope requires documented justification."
name: "Environment Variable Scope"
applyTo: "src/nucleus/**/*.nix, src/nucleus_*/**/*.nix, src/nucleus_windows/**/*.py, src/nucleus_windows/host/**/*.yml"
---

# Environment variable scope

Every env var is all-process by default. Narrower scope needs an inline `# WHY:` comment.

## Registry

The `catalog` in `src/nucleus/config/env-secrets.nix` holds per-host `values`, a `why`, and an optional `userSpecific` flag. Helpers: `allVars`, `systemVars`, `macBookAllVars`, `toJsonManifest`. PATH lives separately in `src/nucleus/config/managed-paths.nix`, where `pathComponents.prepend` and `pathComponents.append` are separate lists and both need handling.

On Windows, `nucleus apply` requires a regular-user caller and raises UAC only from an interactive console without strict mode; `--params-json` convergence runs as Administrator, while `nucleus bootstrap` refuses Administrator sessions except `--force-admin`. The DSC mirror keeps the same scope split: non-user-specific entries go to `system/env.dsc.yml` at Machine scope, user-specific ones to `user/env.dsc.yml` at User scope. Elevation failure is a hard error. `NUCLEUS_NONINTERACTIVE=1` is invocation-scoped, set by the root `--non-interactive` flag, launchers, activation, scheduled units, and strict child environments; it is never provisioned in `src/nucleus/config/env-secrets.nix` or DSC environment catalogs.

An entry keyed to a single host resolves to null elsewhere, and consumers guard on that rather than substituting a default, so a host that manages no such value keeps whatever its session environment provides.

## Delivery

The catalog is the single source of truth for anything that must reach more than one surface: POSIX shells read `allVars` through Home Manager session variables, macOS GUI processes read `macBookAllVars` through the `gui-env` agent (`launchctl setenv`), and PowerShell reads the value substituted into its shared `src/nucleus_utils/shell/profile.ps1.in` template by `src/nucleus_utils/pwsh.nix` on POSIX or `src/nucleus_windows/shell_profile.py` on Windows.

A framework export that reaches one shell family is not enough. nix-darwin, for example, exports the GPG agent environment for zsh, bash, and fish from the snippet it sources in `/etc/zshenv`, so a PowerShell started outside a zsh parent has no `SSH_AUTH_SOCK` and falls back to an `IdentityFile` it cannot read. A value a provisioned shell or GUI process needs belongs in the catalog, or the uncovered surface carries a `# WHY:`.

POSIX toolchain values (`CC`, `DEVELOPER_DIR`, and friends) never name a raw `/nix/store` path: they route through stable symlinks under the host SYSTEM root (`<root>/toolchains/<name>`) that activation repoints each apply (`src/nucleus/config/toolchain-links.nix`), so `nix-collect-garbage` cannot leave an inherited value dangling.

`RIP_GRAVEYARD` is `userSpecific = true`, so Windows writes it at User scope from `user/env.dsc.yml` and each value names that user's own nucleus root. The directory is created by POSIX activation (`ensureRipGraveyard`) and by `src/nucleus_windows/safe_delete_shims.py` on Windows rather than by the variable alone, because an activation, cron, or elevated session does not necessarily carry user scope; `nucleus gc graveyard` falls back to `<USER root>/state/rip/graveyard` for the same reason.

## Cross-host exceptions

| Var | macOS | NixOS | Windows | Rationale |
| --- | --- | --- | --- | --- |
| `NUCLEUS_REPO_ROOT` | `/Library/Application Support/nucleus/repo-root` + session/GUI env | `/var/lib/nucleus/repo-root` + `environment.variables` | Machine registry via `nucleus apply` | All-process root for out-of-store symlinks + cwd-independent commands. POSIX matches Windows Machine scope. |
| `NIX_SSL_CERT_FILE` | daemon env | none | none | No system CA bundle on macOS. |
| `NUCLEUS_HOST` | daemon env | daemon env | none | Not meaningful on Windows. |
| `OLLAMA_HOST` | gui-env agent | none | none | CLI routes via LiteLLM proxy. |

Everything else is the same value at the same scope on every host.

## Valid narrower scopes

Incorrect behavior for unintended consumers (`CC`/`CXX`/`LD` on macOS), platform-specific values (`DEVELOPER_DIR` off macOS), and values infeasible at build time (`NUCLEUS_REPO_ROOT` on NixOS). "CLI-only" is not valid on NixOS or Windows. On macOS the `launchd` domains are separate and bridged by `macosGuiEnvPath`.

## Tests

`tests/src/nucleus/config/env-parity-tests.nix` checks the catalog against the DSC scope split and reads both Windows env files. A new variable needs coverage there.

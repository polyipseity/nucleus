---
description: "Use when configuring environment variables across hosts. Default scope is all-process; narrower scope requires documented justification."
name: "Environment Variable Scope"
applyTo: "src/nucleus/**/*.nix, src/nucleus_*/**/*.nix, src/nucleus_windows/**/*.py, src/nucleus_windows/host/**/*.yml"
---

# Environment variable scope

Every env var is all-process by default; narrower scope needs inline `# WHY:`. The `catalog` in `src/nucleus/config/env-secrets.nix` holds per-host `values`, `why`, and optional `userSpecific`; PATH lives in `src/nucleus/config/managed-paths.nix` with separate `prepend` and `append` lists. Windows applies non-user-specific entries at Machine scope and user-specific ones at User scope; elevation failure is a hard error. `NUCLEUS_NONINTERACTIVE=1` is invocation-scoped, not in `env-secrets.nix`/DSC.

Host-keyed entries resolve to null elsewhere; consumers guard instead of substituting defaults. Delivery must cover POSIX shells, macOS GUI processes through `gui-env`, and PowerShell through `src/nucleus_utils/shell/profile.ps1.in` (`src/nucleus_utils/pwsh.nix` on POSIX, `src/nucleus_windows/shell_profile.py` on Windows). Toolchain values use stable SYSTEM root symlinks, never raw `/nix/store` paths. `RIP_GRAVEYARD` is userSpecific and its directory is created by activation, not by the variable alone.

Valid narrow scopes are incorrect behavior for unintended consumers, platform-specific values, and build-time infeasibility. `"CLI-only"` is invalid on NixOS and Windows. Parity tests live in `tests/src/nucleus/config/env-parity-tests.nix`; a new variable needs coverage there.

Exception table and path details: `.agents/skills/nucleus-platform/references/env-variable-scope.md`.

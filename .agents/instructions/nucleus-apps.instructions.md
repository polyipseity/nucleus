---
description: "Use when adding, renaming, or reviewing nucleus command-surface entries (flake apps, scripts/*.sh/.ps1, or subcommand dispatch). Covers the canonical command set, the no-new-single-purpose-command rule, internal-invocation policy, Windows parity, completion generation, and the agent-host-shell wrapper location."
name: "Nucleus Command Surface"
applyTo: "src/flake.nix, scripts/**/*.sh, scripts/**/*.ps1, src/scripts/**/*.sh, src/nucleus_check/completions/**, src/modules/shell/default.nix"
---

# Nucleus command surface

Declare every command once in `mkNucleusApps` (`src/flake.nix`); PATH, `nix run`, and `packages` derive from it. The `apps` output strips the `nucleus-` prefix. `nucleus-service-watchdog` (daemon, store path only) and the Darwin-only `nucleus-macos` activation helper are injected into `nucleusApps` outside it, so neither carries a completion or `--help` surface; `nucleus-utils` groups utilities. A service is never a command: `camilladsp-heartbeat` is reached through `nucleus-svc daemon camilladsp-heartbeat`, the argv its supervisor runs and the host `MANUAL.md` names.

Adding functionality: add a subcommand to an existing command, or register a new top-level one as a `src/nucleus_<name>/` package with one `mkNucleusApps` entry; non-user-facing work stays a plain module. Every listed command needs a Windows path, because `src/nucleus_windows/app_shim.py` writes a `nucleus-<name>.cmd` shim for each one it finds an implementation for. Internal code never calls a `nucleus-*` PATH command; use the entry module, the flake attr, or the store path.

`src/modules/completions/nucleus-apps.json` is generated from `mkNucleusApps`; regenerate manifest and completions in the same change and never hand-edit generated files. `nucleus-bootstrap` installs deps only and may call apply after. Windows self-elevates for `%ProgramData%\nucleus\bin`. A command keeps a `.ps1` twin only while that host still needs a PowerShell implementation; a ported command runs its Python package on every host. The VS Code agent host wrapper is system-level, never per-user.

Details: `.agents/skills/nucleus-platform/references/nucleus-apps.md`.

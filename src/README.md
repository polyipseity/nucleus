# Source tree

`src/` is the Nix flake root. It holds declarative configuration for MacBook (nix-darwin), NixOS, and Windows (WinGet DSC).

## Top level

| Path | Role |
|------|------|
| `flake.nix` / `flake.lock` | Flake entry, packages, the `nucleus` app, host configurations |
| `nucleus_macos/`, `nucleus_nixos/`, `nucleus_windows/` | Per-host modules, host payloads, manuals, and platform modules |
| `nucleus/` | Shared core, Nix plumbing, and environment catalog |
| `users/` | Per-user overlays, see [users/README.md](users/README.md) |
| `nucleus_utils/` | Shared utilities and approved file payload, see below |
| `secrets/` | Repo-level SOPS YAML |
| `nucleus_vm/` | VM templates and per-platform artifact dirs |
| `lockfiles/` | Non-flake lockfiles; `flake.lock` must stay beside `flake.nix` |
| `nucleus_*/` | `nucleus/` shared core plus one package per `nucleus <command>` and platform implementation |

## Host packages

- **MacBook** and **NixOS**: `.nix` modules and `MANUAL.md` for steps that cannot be automated; NixOS also carries `activation.nix`.
- **Windows**: DSC YAML under `host/system/` and `host/user/`, platform payloads under `src/nucleus_windows/platform/`, and Python implementation in `src/nucleus_windows/`.

## Nix packages

Shared Nix plumbing (`home.nix`, `core/default.nix`, `environment/`, `posix/`, `config/`, `users/`) lives in `src/nucleus/`. Domain packages own their Nix modules and configs: `src/nucleus_ai/`, `src/nucleus_cloud/`, `src/nucleus_gc/`, `src/nucleus_integrations/`, `src/nucleus_packages/`, `src/nucleus_svc/`, `src/nucleus_utils/`, and `src/nucleus_vm/`. macOS-only modules live in `src/nucleus_macos/platform/`.

Machine-wide app config belongs in `src/nucleus_*/configs/` and `src/nucleus/config/`. Per-user homedir config belongs under `users/`.

## `scripts/` and the Python packages

Command logic is Python: one `nucleus` executable dispatches to the command packages under `src/nucleus_<name>/`, with shared code in `src/nucleus/`. `src/flake.nix` builds that one package and exposes one `nucleus` flake app, so every command runs the same Python on macOS, NixOS, and Windows.

Approved payload that runs as a file lives inside its owning package under `src/nucleus_utils/`: `shell/` holds the shell shims, guards, handover, and profile templates; `configs/` holds shared data and templates; `harness/` holds the harness bridge filter and decision schema. Naming rules are in `script-authoring.instructions.md`.

`src/nucleus_check/completions/nucleus-apps.json` carries the single command manifest `["nucleus"]`; `packages.nucleus-apps` builds it and checks compare it byte-for-byte. Commands register through `pyproject.toml` `nucleus.commands` entry points and `COMMAND_FLAGS` in `src/nucleus/core/flags.py`. See [scripts/README.md](../scripts/README.md).

## Apply

From this directory: `nix run ./src#nucleus -- apply` on macOS or NixOS, or `nucleus apply` on Windows. In a checkout, `scripts/apply.py` runs `nucleus apply` through locked uv.

Policy and invariants: `AGENTS.md` and `.agents/instructions/`.

## Directory roots

Nucleus owns at most **two native roots per host**: one USER root and one SYSTEM root, both fully native per-OS, plus a `~/.nucleus` convenience hub (Windows: `%USERPROFILE%\.nucleus`) for every user. User-intended dirs (`clouds`, `dev`, `virtual machines`, `Pictures/wallpapers`, `Downloads`) are excluded and stay as is.

**Hard rule: nucleus code references only root paths** (`<root>/logs`, `<root>/state`, `<root>/config`, `<root>/run`, `<root>/caddy`). The physical conventional locations (`/var/log/nucleus`, `~/Library/Logs/nucleus`, `/run/nucleus`, `~/.local/state/nucleus`, …) are reached only via root→conventional symlinks created by activation (and by systemd `StateDirectory`/`LogsDirectory`/`RuntimeDirectory`). They must never appear in service runtime code. Symlink direction is fixed: `~/.nucleus` → roots, and roots → conventional targets. Never reversed. `~/.nucleus` is never a data root and is never written to by services.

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

Accepted exceptions (not nucleus roots, left unchanged): `/usr/local/*` (impure Homebrew/fuse-t/battery), `/nix` (OS `synthetic.conf`), `%USERPROFILE%\.agents` (standard agent-tool location), `/run/secrets` (sops-nix default), `C:\ProgramData\ssh` (OS-owned), scheduled-task registry/HKLM/HKCU env vars, and `/etc/nucleus/bin` (nvim two-mechanism path).

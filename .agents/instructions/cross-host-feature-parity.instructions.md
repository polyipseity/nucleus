---
description: "Use when adding or changing capabilities across hosts, GC timing, or provisioned symlinks."
name: "Cross-Host Feature Parity"
applyTo: "src/modules/**/*.json, src/modules/**/*.nix, src/hosts/**/*.nix, src/hosts/Windows/**/*.yml, scripts/**/*.{sh,ps1}, src/scripts/**/*.{sh,ps1}, scripts/gc.*"
---

# Cross-host feature parity

## Upstream workarounds registry: .agents/instructions/upstream-workarounds.instructions.md

Same capability on every host. One Python codebase (`src/nucleus/` plus one `src/nucleus_*/` package per command) runs on all three, so a host difference is a narrow dispatch on `Host` (`src/nucleus/core/platform_.py`), never a second implementation. Shared Nix lives in `src/modules/`; a per-platform module lives in `src/platforms/<Platform>/modules/`, and a value that genuinely differs splits on `pkgs.stdenv.hostPlatform.isDarwin` or a `match` on `Host`. PowerShell is for what Windows alone needs: `src/hosts/Windows/**/*.dsc.yml`, their helper modules in `src/platforms/Windows/modules/` (`Ensure-Tool.psm1`, `Format-NucleusOutput.psm1`), and the shell profile. Never a `.sh` path on Windows. A difference needs `# WHY:`. Evaluate MacBook, NixOS, and Windows before writing and implement all applicable hosts together; state implemented, already in parity, or not practical yet. Sweep packages, tooling, security, desktop, remote access, secrets, editor, git, power, network, and automation.

Windows imperative parity needs config, cleanup, idempotence, managed-state-only changes, and an enable/disable toggle wired in `src/nucleus_windows/apply.py`; failed starts warn without aborting.

All kills, restarts, and health repairs go through `nucleus_svc.actions` (the `nucleus svc` surface), with the launchd and systemd backends in `src/nucleus_svc/supervisors.py`; restart each daemon once per activation. Services default to persistent daemons; oneshot classes live in `.agents/skills/nucleus-service/references/service-firing-policy.md`. A cross-host tool lands in `managedPackages` (`src/modules/core.nix`) and `src/hosts/Windows/system/packages.dsc.yml` together; Windows source builds pin commit hashes. GC precedence: CLI flag, per-tool env, master flag or env, Nix default, then `7d`/`7`.

Every provisioned symlink is writable and delete-protected where possible; NixOS verifies by detection. Read-only is required for Nix store targets; deviations need `# WHY:`. Details and the imperative-code list: `.agents/skills/nucleus-platform/references/cross-host-feature-parity.md`.

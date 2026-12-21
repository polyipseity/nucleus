---
description: "Use when changing Nix store policy, GC thresholds, script bundling, or store-space audits in nucleus. Documents rejected approaches, host filesystem limits, the app `$out` layout, and GC semantics."
name: "Nix Store Space"
applyTo: "src/nucleus/posix/base.nix, src/nucleus/config/nix/**, src/flake.nix, src/nucleus/config/script-tree.nix, src/modules/lib/gc-options.nix, src/nucleus_gc/**"
---

# Nix store space policy

## Store settings

Settings live in [`posix/base.nix`](../../../../src/nucleus/posix/base.nix) (NixOS `nix.settings`) and [`nix.custom.MacBook.conf`](../../../../src/nucleus/config/nix/nix.custom.MacBook.conf) on MacBook (`nix.enable = false` under Determinate Nix, deployed as `/etc/nix/nix.custom.conf`). Read them there instead of trusting a copy. Under Determinate the macOS daemon's CPU and I/O priority are not configurable at all, so `max-jobs`/`cores` are the lever there, which is why the scheduling options exist only in the NixOS branch. `min-free`/`max-free` are GC pressure thresholds; the `nucleus apply health-check` `--min-free-bytes` (16 GB) is a separate system-wide check and not the same number.

Two invariants are invisible in those files. `keep-derivations`/`keep-outputs` stay `true` because `nix-shell` and rollback need them. GC is age-based (`nix-collect-garbage --delete-older-than` in `posix/base.nix`, [`nixgc.py`](../../../../src/nucleus_gc/nixgc.py), [`cli.py`](../../../../src/nucleus_gc/cli.py)), never `-d`.

Generation retention keeps the newest `generationsKeep` (default 7) and anything newer than `expiry` (default 7d), configured in [`gc-options.nix`](../../../../src/modules/lib/gc-options.nix) and overridable through `NUCLEUS_GC_GENERATIONS_KEEP` / `NUCLEUS_GC_EXPIRY` or the `nucleus gc` flags.

Scheduling: daily `nixStoreGc` runs `nucleus gc nix-store`; weekly `gc-weekly` runs `nucleus gc` as root plus the user homedir via `sudo -u`.

A collection that has held the store lock for an hour with no CPU-time growth between two watchdog ticks is stalled, not slow. The system watchdog reclaims it with SIGTERM, then SIGKILL after `NUCLEUS_STORE_LOCK_RECLAIM_GRACE` (default 30 s), acts at most once per `NUCLEUS_STORE_LOCK_RECLAIM_COOLDOWN` (default 6 h), and never restarts the Nix daemon. A collection younger than `NUCLEUS_STORE_LOCK_STALL_SECONDS` (default 3600) or one still burning CPU is left alone, so the bound on our own jobs (600 s) keeps them out of reach of this policy.

Host `/nix`: MacBook is the APFS volume (Determinate). NixOS is Btrfs `@nix` ([`disks.nix`](../../../../src/nucleus_nixos/host/hardware/disks.nix), [`btrfs-options.nix`](../../../../src/nucleus_nixos/host/btrfs-options.nix)) with `compress-force=zstd` and `noatime`; the NixOS guest image uses the same layout ([`src/nucleus_vm/NixOS/formats/`](../../../../src/nucleus_vm/NixOS/formats/)).

## Btrfs measurement and maintenance

`compress-force=zstd` on `@` and `@nix` forces on substituted paths ([nix#3550](https://github.com/NixOS/nix/issues/3550)), so `df` and `du` under-report. Measure with `compsize` or `btdu`.

NixOS runs `duperemove` weekly over `/nix/store` from `gc-weekly` into `nixgc.duperemove` in [`nixgc.py`](../../../../src/nucleus_gc/nixgc.py) with `--hashfile=/var/lib/duperemove/hashfile`. `nucleus gc --no-duperemove-gc` opts out.

## `$out` layout and runtime copies

`writeNucleusShellApplication` ([`flake.nix`](../../../../src/flake.nix)) builds the single `nucleus` package at `$out/bin/nucleus` with every command Python package in one script tree, and separately builds the declared Nautilus launcher helper binaries (`nucleus-<launcher>`). Each call symlinks `$out/src` to that call's compiled script tree ([`script-tree.nix`](../../../../src/nucleus/config/script-tree.nix)). Call-site rules are in [`nix-authoring.md`](nix-authoring.md).

| Host | Store FS |
| ---- | -------- |
| MacBook | APFS (`/nix` volume) |
| NixOS | Btrfs `@nix` |
| Windows | No Nix store |

Copies out of the store are plain `shutil` copies: `nucleus_macos.deploy_app_bundles` copies each Service bundle into `~/Applications` because LaunchServices does not follow symlinks. `core/default.nix` registers the same `pkgs.<attr>` in `environment.systemPackages` and `home.packages` to get one store path with dual PATH entries.

## Rejected

| Item | Why |
| ---- | --- |
| `keep-derivations` / `keep-outputs = false` | breaks `nix-shell` and rollback |
| `nix store optimise` after every rebuild | too slow; `auto-optimise-store` plus `nix.optimise.automatic` covers it |
| `nix-collect-garbage -d` | destructive; age-based GC exists |

## Store audit

Opt in with `--store-audit` or `NUCLEUS_HEALTH_CHECK_STORE_AUDIT=1`. Duplicate checkouts each pin a `.direnv/flake-inputs` GC root, so a store that will not shrink usually means stale repos: consolidate them or run `nucleus gc`.

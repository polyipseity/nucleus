---
description: "Use when changing Nix store policy, GC thresholds, script bundling, or store-space audits in nucleus. Documents rejected approaches, host filesystem limits, the app `$out` layout, and GC semantics."
name: "Nix Store Space"
applyTo: "src/nucleus/posix/base.nix, src/nucleus/config/nix/**, src/flake.nix, src/nucleus/config/script-tree.nix, src/nucleus_gc/gc-options.nix, src/nucleus_gc/**"
---

# Nix store space policy

## Store settings

Thresholds come from [`space-policy.json`](../../../../src/nucleus/space-policy.json): `minFreeBytes` is 16,000,000,000 (16 GB) and `maxFreeBytes` is 64,000,000,000 (64 GB). It feeds `min-free`/`max-free` in [`posix/base.nix`](../../../../src/nucleus/posix/base.nix) (NixOS `nix.settings`) and [`nix.custom.MacBook.conf`](../../../../src/nucleus/config/nix/nix.custom.MacBook.conf) on MacBook (`nix.enable = false` under Determinate Nix, deployed as `/etc/nix/nix.custom.conf`), plus the `nucleus apply health-check` `--min-free-bytes` check, whose default is `minFreeBytes` and whose help renders that policy value. Read the JSON there instead of trusting a copy. Under Determinate the macOS daemon's CPU and I/O priority are not configurable at all, so `max-jobs`/`cores` are the lever there, which is why the scheduling options exist only in the NixOS branch.

Apply's POSIX health check measures free space with `shutil.disk_usage` on the filesystem holding the Nix store: it fails with an F1 error when free space is below the floor and names the path plus MiB/GiB text. `--min-free-bytes 0` disables only that disk check with the F1 notice `health: disk space check disabled (--min-free-bytes 0)`, and connectivity, secrets, log, and store checks still run. Windows apply preflight runs the system-drive check against the same `minFreeBytes`.

Windows Storage Sense is configured in [`storage-sense.dsc.yml`](../../../../src/nucleus_windows/host/system/storage-sense.dsc.yml) from the Microsoft Policy CSP Storage contract: `AllowStorageSenseGlobal = 1`, `AllowStorageSenseTemporaryFilesCleanup = 1` (temporary files enabled), `ConfigStorageSenseGlobalCadence = 1` (daily at 12:00 local time), `ConfigStorageSenseDownloadsCleanupThreshold = 0` (Downloads cleanup explicitly excluded, so Storage Sense never deletes files there), and `ConfigStorageSenseRecycleBinCleanupThreshold = 30` days. No scheduled task or script cleans Downloads.

Two invariants are invisible in those configs and `space-policy.json`. `keep-derivations`/`keep-outputs` stay `true` because `nix-shell` and rollback need them. GC is age-based (`nix-collect-garbage --delete-older-than` in `posix/base.nix`, [`nixgc.py`](../../../../src/nucleus_gc/nixgc.py), [`cli.py`](../../../../src/nucleus_gc/cli.py)), never `-d`.

Generation retention keeps the newest `generationsKeep` (default 7) and anything newer than `expiry` (default 7d), configured in [`gc-options.nix`](../../../../src/nucleus_gc/gc-options.nix) and overridable through `NUCLEUS_GC_GENERATIONS_KEEP` / `NUCLEUS_GC_EXPIRY` or the `nucleus gc` flags.

Scheduling: daily `nixStoreGc` runs `nucleus gc nix-store`; weekly `gc-weekly` runs every seven days (`StartInterval` seven days on macOS) and disables the daily-owned steps with `nucleus gc --no-system-gc --no-nix-gc --no-log-gc --no-sccache-gc` as root plus the user homedir via `sudo -u`.

`NUCLEUS_STORE_LOCK_DEADLINE` (default 600 seconds, `0` or negative disables) bounds only the interval after Nix prints `waiting for the big garbage collector lock`; `NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL` (default 30 seconds) prints elapsed wait notices while the wait continues. Apply's rebuild watch ends when a line no longer carries the marker and reports the acquired wait; the daily gc watch ends at `finding garbage collector roots`. On expiry the child tree gets SIGTERM, then SIGKILL after 1 s, and the caller reports the command, waited seconds, deadline, and last-output age: apply exits 124 and `nucleus gc nix-store` warns and returns 1. Nothing in nucleus reclaims a store lock.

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

Opt in with `--store-audit`. Duplicate checkouts each pin a `.direnv/flake-inputs` GC root, so a store that will not shrink usually means stale repos: consolidate them or run `nucleus gc`.

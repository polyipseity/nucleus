---
description: "Use when changing Nix store policy, GC thresholds, script bundling, disk-space checks, or Windows cleanup in nucleus. Documents rejected approaches, host filesystem limits, the app `$out` layout, and GC semantics."
name: "Nix Store Space"
applyTo: "src/nucleus/posix/base.nix, src/nucleus/config/nix/**, src/flake.nix, src/nucleus/config/script-tree.nix, src/nucleus_gc/gc-options.nix, src/nucleus_gc/**, src/nucleus/space-policy.json"
---

# Nix store space policy

Store thresholds come from `src/nucleus/space-policy.json`: `minFreeBytes` (16,000,000,000) and `maxFreeBytes` (64,000,000,000), which feed Nix `min-free`/`max-free` and the apply health-check default. `keep-derivations` and `keep-outputs` stay true, GC is age-based (`nix-collect-garbage --delete-older-than`), never `-d`. Retention keeps newest `generationsKeep` (7) and anything newer than `expiry` (7d), overridable by `NUCLEUS_GC_GENERATIONS_KEEP` / `NUCLEUS_GC_EXPIRY`. Daily `nixStoreGc` and weekly root-plus-user `gc-weekly` run on schedule.

POSIX apply requires 16 GB free on the filesystem holding the Nix store; `--min-free-bytes 0` disables only the disk check with an F1 notice and still runs connectivity, secrets, log, and store checks. Windows preflight checks system-drive free space against the same floor. Windows Storage Sense keeps temporary-files cleanup enabled, runs daily at 12:00, expires Recycle Bin items after 30 days, and leaves Downloads excluded (`ConfigStorageSenseDownloadsCleanupThreshold = 0`).

`NUCLEUS_STORE_LOCK_DEADLINE` (default 600 seconds, `0` disables) bounds only the interval after Nix prints `waiting for the big garbage collector lock`; `NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL` (default 30 seconds) prints elapsed wait notices; expiry stops the bounded child, reports its command and last-output age, and makes apply exit 124 while daily gc warns and returns 1; nothing in nucleus reclaims a store lock.

Btrfs `compress-force=zstd` underreports `df`/`du`; measure with `compsize` or `btdu`. NixOS runs weekly `duperemove` over `/nix/store` from the weekly `nucleus gc` run; opt out with `--no-duperemove-gc`. `writeNucleusShellApplication` puts scripts and src under `$out` with shared derivations; reflinks apply to wallpaper and VM images, while `equaliser` and `camillagui-backend` must be copied. Rejected: disabling keep flags, `nix store optimise` after every rebuild, `-d` GC. Store audit: `--store-audit`.

Details: `.agents/skills/nucleus-platform/references/nix-store-space.md`.

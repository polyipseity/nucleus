---
description: "Use when editing cloud-drive mounts, replicas, Finder favorites, or related setup scripts and tests."
name: "Cloud Drives and Finder Favorites"
applyTo: "src/nucleus_cloud/cloud-drives.nix, src/nucleus_macos/platform/default.nix, src/nucleus_windows/cloud_drive_catalog.py, src/nucleus_windows/script_entries.py, src/nucleus_windows/apply.py, src/nucleus_cloud/**, src/nucleus_macos/host/MANUAL.md, src/nucleus_nixos/host/MANUAL.md, src/nucleus_windows/host/MANUAL.md"
---

# Cloud drives and Finder favorites

## Terminology

Mounts are live access through `rclone mount`; replicas are a materialized local copy through `rclone sync` (pull-only, remote to local). Keep the vocabulary consistent across Nix options, the Windows registry, scripts, and tests. Replica automation never writes to a remote: no push or bisync path in scripts, wrappers, tasks, or tests.

## Path ownership

Mount and replica paths live under managed user home paths (`~/clouds/*`, `%USERPROFILE%\clouds\*`) and must be real directories on every host. A managed path that is a symlink or reparse point fails apply and setup with a clear error; Windows checks reparse points explicitly. On macOS, `~/clouds/iCloudReplica` symlinks to `~/Library/Mobile Documents` so native iCloud storage is not duplicated.

## Setup and update

Treat remote ids (`remoteName`, `id`) as stable identity keys; update mutable metadata such as display labels only when they change. Keep `RCLONE_CONFIG_PASS` handling explicit and non-interactive after secrets materialize. Validate a remote with a root-level `rclone lsd` on `/`, since a partially accessible subpath otherwise looks valid. Path convergence belongs in reusable user modules; repeated applies converge without duplicate mounts or directories.

## Finder favorites

Never write `FavoriteItems.sfl*` archives with NSKeyedArchiver or JXA, and never rely on `sfltool`. Ensure canonical directories exist (`~/dev`, `~/clouds`, standard user folders), then enforce the exact ordered list with `mysides` in activation. `mysides add` takes URI-encoded URLs (space as `%20`), encoded with Nix `builtins.replaceStrings`, not in the shell. Restart Finder, sharedfilelistd, and cfprefsd; log a logout/login hint when the sidebar cache stays stale.

## Replica sync performance

rclone listing and comparison takes 5-15 minutes for a full-root incremental sync. Runtime sync paths keep backend defaults and no throttle flags (`--checkers 1`, `--transfers 1`); only bounded root-access probes may be defensive, and inter-run spacing accounts for a multi-minute run. Platform exceptions carry an inline `# WHY:`; anything that cannot be automated gets a host `MANUAL.md` step in the same change. Drop assertions for removed flags or deprecated paths.

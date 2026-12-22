---
description: "Use when deciding whether a config belongs in src/nucleus_*/configs/, src/nucleus/config/, or src/users/, or wiring per-user overlay selectors."
name: "User Config Placement"
applyTo: "src/nucleus/config/**, src/nucleus/**/*.nix, src/nucleus_*/configs/**, src/users/**, src/nucleus_*/**/*.nix, src/nucleus_windows/**/*.py, AGENTS.md"
---

# User config placement

Machine-wide singletons live in `src/nucleus_*/configs/` and `src/nucleus/config/`, one per host (system gitconfig, camilladsp, ssh/sshd, VM templates). Per-user homedir config lives in `src/users/default/` as the template plus `src/users/<username>/`, usually a writable symlink, with only first-level entries in the overlay. Registry domains are `src/users/default/*.json` with a co-located schema; per-user files point at `"$schema": "../default/<domain>.schema.json"`.

An app supporting both scopes splits: system in `src/nucleus_*/configs/` or `src/nucleus/config/`, user in `src/users/default/`. Git does this.

## Merge semantics

`src/nucleus/users/registry.nix` deep-merges with `lib.recursiveUpdate`: the user file wins and arrays replace wholesale by design. Host-varying fields use `MacBook`/`NixOS`/`Windows` maps that loaders resolve to scalars. `cloud-drives.json` carries `replicaGc` beside `mounts`/`replicas`; Jellyfin sync unions accounts across users (`src/nucleus_apply/jellyfin.py`, `src/nucleus_windows/apply.py`).

## Overlay selectors

Only first-level files and directories take part, never deeper paths independently: `selectFile "plasma" "desktop/nucleus-manual.desktop"` gives the user `plasma/desktop/` entirely, and `wallpapers/encrypted/` replaces all defaults. Iterate with `listFirstLevelEntries`, resolve with `selectFirstLevelEntry`.

Every `src/users/` tree reaches its content through a selector, never a hardcoded `src/users/default/...` path in deployment code. Hardcoded references are allowed only in selectors, registry loaders, and default-baseline tests.

| Mechanism | POSIX | Windows | Activation |
| --- | --- | --- | --- |
| Host-specific file | `selectSource` | `Resolve-UserConfigSource` | N/A |
| File path, any depth | `selectFile` | `Resolve-UserConfigFile` / `Deploy-UserWritableSymlink` | `nucleus utils user-config file` |
| First-level entry | `selectFirstLevelEntry` | `Resolve-UserConfigFirstLevelEntry` | `nucleus utils user-config entry` |
| First-level names | `listFirstLevelEntries` | `Get-UserConfigFirstLevelEntryList` | `nucleus utils user-config list` |
| Wallpaper encrypted | `listEncryptedWallpaperBlobs` | `Get-WallpaperEncryptedBlobList` | N/A |
| Wallpaper unencrypted | `listUnencryptedWallpaperFiles` | `Get-WallpaperUnencryptedFileList` | N/A |
| Registry JSON | `src/nucleus/users/registry.nix` | `nucleus.core.users` | `nucleus.core.users` |

Wallpapers have two entries under `src/users/default/wallpapers/`: `encrypted/` (SOPS blobs decrypted to `~/Pictures/wallpapers/`) and `wallpapers/` (images, writable symlink to the same directory).

Testing uses fixture trees or temp dirs, never a production `src/users/<username>/` (`testing.instructions.md`).

## Anti-patterns

Per-user config in `src/nucleus_*/configs/` or `src/nucleus/config/`, hardcoded `src/users/default/...` in deployment or activation code, the same config in both trees, mixed machine and user scope in one tree, and second-level overlay overrides.

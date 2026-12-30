---
description: "Use when editing the lockfile, its enforcement lib, or the update lockfile action."
name: "Lockfile Enforcement"
applyTo: "src/lockfiles/lockfile.json, src/lockfiles/lockfile.schema.json, src/lockfiles/rproject.toml, src/lockfiles/rv.lock, src/nucleus_update/**, src/nucleus_windows/**"
---

# Lockfile enforcement

`src/lockfiles/lockfile.json` pins tool versions; `lockfile.schema.json` is the authoritative field list. Every section is required and may be `{}`. Homebrew has no native lockfile or per-cask pin: taps follow `flake.lock` revisions (`mutableTaps = false`), `auto_updates` casks move on their own, and the only Homebrew data here is `suggestions.homebrew.masApps` (App Store ids are not versions).

Update with `nucleus update`; Nix pins come from `nix flake lock` in `src/`. The uv updater skips `.uv[<pkg>]` object values; bun and pi skip object-shaped pins. `psgallery` recomputes the nupkg hash for object entries, warning and leaving the entry unchanged when the hash cannot be fetched.

## Two tiers

Pinned root is authoritative; enforcement compares installed versions and hard-fails on drift. `suggestions` is warn-only, never enforced, never fails a check. Anything that can only warn, plus VCS/rev pins, cross-host tooling, and non-authoritative data, belongs in `suggestions`. `cursor` is a pinned root for the superpowers checkout only; extension lists live under `suggestions.cursor` and `suggestions.vscode`. `whisper` is the only pinned root with no registry entry because it pins a data file.

No cross-lockfile duplication: `flake.lock` owns nixpkgs and Homebrew tap revisions. Nix modules naming packages are not lockfiles. `suggestions.vscode` is the intentional exception because Windows cannot evaluate Nix and `code --install-extension` needs a version; its probe `_lfe_check_vscode` is warn-only.

rv commits `src/lockfiles/rv.lock` beside `src/lockfiles/rproject.toml`, and only Windows syncs it: the Windows apply skips an absent manifest, generates an absent lockfile, and runs `rv sync --locked` when the lockfile is present. POSIX hosts take R and its libraries from the Nix R wrapper, so their activation never runs the sync. uv tool locks are preview-gated and per-tool, so uv versions stay in `lockfile.json`. Homebrew, Scoop, and WinGet have no repo-committable lockfile; WinGet stays ID-based on purpose.

## PSGallery and whisper

`psgallery` is pinned from PSGallery itself: nixpkgs ships `pwsh` but not the pinned modules. PSGallery has no release-age delay, so entries are a version string or `{version, hash}`; `hash` is the SRI of the SHA256 for `https://www.powershellgallery.com/api/v2/package/<Name>/<Version>`, as recorded by `nix store prefetch-file --json --hash-type sha256`. `_lfe_check_psgallery` checks installed module versions only; the extracted module cannot verify the nupkg hash, which pins the declarative fetch.

Whisper weights ship in no package manager, so entries are always `{revision, hash, url}` objects. `revision` is the upstream commit `url` resolves to and must appear in it, because HuggingFace `main` is mutable. Upgrade both fields with `nix store prefetch-file`. Both probes rehash the deployed copy under `<nucleus USER root>/models` and compare it against the hex `_sri_hex` decodes from the SRI pin, because `context.sha256_of_file` answers hex while the pin records base64. Hashing the deployed copy is deliberate; the first Windows install of hermes-agent still needs one real run.

## Probes and superpowers

Probe logic lives in `src/nucleus_update/verify.py` (`_bun`, `_uv`, `_model`, `_psgallery`, and the rest behind `run`, called by `nucleus update lockfile --verify-installed`). Check and test steps never call it; step 05 checks structure separately and step 07 validates the file against its schema. Probes cover packages declared for the current host in `src/nucleus_packages/desired.json`. A `pin: "flake:<node>"` has no lockfile version and is resolved against `src/flake.lock` and checked against uv's `direct_url.json`; `{source, rev}` pins use the same path on both hosts.

`cursor.superpowers` is the single source-plus-rev pin. POSIX `builtins.fetchGit` in `agents.nix` checks it out at build time and activation symlinks `<nucleusUserRoot>/plugins/superpowers` to the store path; the `_superpowers` probe verifies the `/nix/store/` target. Windows `src/nucleus_windows/superpowers.py` clones it to `%LOCALAPPDATA%\nucleus\plugins\superpowers`, checks out detached, and links the pi extension and opencode plugin; the same probe verifies HEAD.

`--verify` exits 1 when the lockfile would change; `--verify-installed` compares installed versions, exits 1 on drift, never writes, and always warns for `suggestions`.

---
description: "Use when editing the lockfile, its enforcement lib, or the update lockfile action."
name: "Lockfile Enforcement"
applyTo: "src/lockfiles/lockfile.json, src/lockfiles/lockfile.schema.json, src/lockfiles/rproject.toml, src/lockfiles/rv.lock, src/nucleus/core/rv_packages.py, src/nucleus_update/**, src/nucleus_windows/superpowers.py, src/nucleus_utils/editors.py"
---

# Lockfile enforcement

`lockfile.json` pins versions; its schema is authoritative and every section is required, possibly `{}`. Homebrew has no cask pins; taps follow `flake.lock`, and only `suggestions.homebrew.masApps` lives here. Update with `nucleus update`; Nix pins come from `nix flake lock` in `src/`. Object-shaped uv, bun, and pi pins are skipped; psgallery recomputes hashes for object entries.

rv commits `src/lockfiles/rv.lock` beside `src/lockfiles/rproject.toml`; only Windows syncs it, skipping an absent manifest, generating an absent lockfile, and running `rv sync --locked` when the lockfile is present. POSIX uses the Nix R wrapper. uv tool locks are preview-gated and per-tool, so uv versions stay in `lockfile.json`. Homebrew, Scoop, and WinGet have no repo-committable lockfile; WinGet stays ID-based on purpose.

Pinned root hard-fails on drift; `suggestions` is warn-only. Anything that can only warn, plus VCS/rev pins and cross-host data, belongs in `suggestions`. `suggestions.vscode` is the sole duplication exception because Windows cannot evaluate Nix. `psgallery` uses version plus nupkg SHA256 and cannot verify the hash against an installed module; whisper uses `{revision, hash, url}` with revision embedded in the URL and rehashes the deployed copy under `<USER root>/models`.

Probes live only in `src/nucleus_update/verify.py` for the update action; step 05 checks structure and step 07 validates the file against its schema. Probes scope to `desired.json` and resolve `flake:` pins against `flake.lock`. `cursor.superpowers` pins source plus rev on both hosts. `--verify` diffs; `--verify-installed` compares installed versions, never writes, and warns for suggestions.

Details: `.agents/skills/nucleus-policy/references/lockfile-enforcement.md`.

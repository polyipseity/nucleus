---
description: "Use when authoring or editing WinGet DSC v3 configuration documents."
name: "WinGet DSC Authoring"
applyTo: "src/nucleus_windows/host/**/*.yml, src/nucleus_windows/host/**/*.json"
---

# WinGet DSC authoring

`system/*.dsc.yml` applies to every user; `user/*.dsc.yml` is per user via `dscConfigFiles` in `src/users/<username>/windows.json`. One file per subsystem; apply order comes from `src/nucleus_windows/apply.py`.

Every document is a DSC v3 configuration document: root `$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json` and a `resources:` list. Each resource has a unique `name`, a `type`, and optional `properties:`, `metadata:`, and `dependsOn:`. Dependencies are resource-id expressions such as `"[resourceId('Microsoft.WinGet/Package', 'GitInstall')]"`. A document never carries a v0.2 key (`configurationVersion`, a root `properties:` wrapper, `resource:`, a root or resource-level `id:`, `settings:`, or `directives:`); `src/nucleus/dsc/document.py` rejects one with the file and line.

`src/nucleus/dsc/engine.py` is the driver: the Windows apply runs `dsc config set --file <doc>` through it, after `src/nucleus/dsc/apply.py` substitutes the wallpaper token into a temporary copy. Dry run with `dsc config test --file <doc>`; full apply runs elevated. The engine is WinGet package `Microsoft.DSC` 3.3.0, pinned in `src/lockfiles/lockfile.json`, declared in `src/nucleus/core/default.nix` `managedPackages` (which generates `src/nucleus_windows/host/system/winget-packages.json`), installed by Windows bootstrap through `NUCLEUS_DSC_VERSION` in `scripts/bootstrap.windows.env` and `PROVISION_WINGET_IDS` in `src/nucleus_bootstrap/windows.py`, and confirmed by a `Microsoft.WinGet/Package` resource in `src/nucleus_windows/host/system/packages.dsc.yml`. `src/nucleus/dsc/convert.py` injects the lockfile's WinGet pin into document copies. `winget-packages.json` is generated and never hand-edited.

Group order: packages, system settings, registry, environment, script. Sort each group case-folded by `properties.id` or `properties.valueName`/`name`. Use `.yml`, `source: winget`, canonical ids from `winget search`, `keyPath`/`valueName`/`valueData` on registry values, the scope `env-variable-scope.instructions.md` assigns, and `%USERPROFILE%` for home. Prefer native v3 resources such as `Microsoft.WinGet/Package` and `Microsoft.Windows/Registry`; the `Microsoft.Windows/WindowsPowerShell` adapter wraps legacy PowerShell DSC resources.

`PSDscResources/Script` requires a simple reliable `TestScript`, no native resource, reliable PATH in both scripts, and a concrete idempotency or `dependsOn` benefit. Keep Get/Test/Set inline in the DSC document; do not add PowerShell helper modules under `src/nucleus_windows/platform/` (reusable logic lives in `src/nucleus_windows/`). Script resources that call a checkout module dot-source `src/nucleus_utils/shell/python-handover.ps1` and pass `-RepoRoot $env:NUCLEUS_REPO_ROOT` when the task runs outside apply. Scoop tools are handled after DSC by `src/nucleus_windows/setup_scoop.py`, never by a Script resource. Avoid duplicates, accidental pins, and commented-out resources; names are verb-noun without `nucleus*`.

Details, path examples, and resource rules: `.agents/skills/nucleus-platform/references/winget-dsc.md`.

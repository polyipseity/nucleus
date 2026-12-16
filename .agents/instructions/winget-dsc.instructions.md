---
description: "Use when authoring or editing WinGet DSC v3 configuration documents."
name: "WinGet DSC Authoring"
applyTo: "src/hosts/Windows/**/*.yml, src/hosts/Windows/**/*.json"
---

# WinGet DSC authoring

`system/*.dsc.yml` applies to every user; `user/*.dsc.yml` is per user via `dscConfigFiles` in `src/users/<username>/windows.json`. One file per subsystem; apply order comes from `src/nucleus_windows/apply.py`.

Every document is a DSC v3 configuration document: root `$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json` and a `resources:` list. Each resource has a unique `name`, a `type`, and optional `properties:`, `metadata:`, and `dependsOn:`. Dependencies are resource-id expressions such as `"[resourceId('Microsoft.WinGet/Package', 'GitInstall')]"`. A document never carries a v0.2 key (`configurationVersion`, a root `properties:` wrapper, `resource:`, a root or resource-level `id:`, `settings:`, or `directives:`); `src/nucleus/dsc/document.py` rejects one with the file and line.

`src/nucleus/dsc/engine.py` is the driver: the Windows apply runs `dsc config set --file <doc>` through it, after `src/nucleus_windows/winget_configuration.py` substitutes the wallpaper token into a temporary copy. Dry run with `dsc config test --file <doc>`; full apply runs elevated. The engine is WinGet package `Microsoft.DSC` 3.3.0, pinned in `src/lockfiles/lockfile.json`, declared in `src/modules/core.nix` `managedPackages` (which generates `src/hosts/Windows/system/winget-packages.json`), installed by Windows bootstrap through `NUCLEUS_DSC_VERSION` in `scripts/bootstrap.env` and `PROVISION_WINGET_IDS` in `src/nucleus_bootstrap/windows.py`, and confirmed by a `Microsoft.WinGet/Package` resource in `src/hosts/Windows/system/packages.dsc.yml`. `src/nucleus_windows/winget_dsc.py` injects the lockfile's WinGet pin into document copies. `winget-packages.json` is generated and never hand-edited.

Group order: packages, system settings, registry, environment, script. Sort each group case-folded by `properties.id` or `properties.valueName`/`name`. Use `.yml`, `source: winget`, canonical ids from `winget search`, `keyPath`/`valueName`/`valueData` on registry values, the scope `env-variable-scope.instructions.md` assigns, and `%USERPROFILE%` for home. Prefer native v3 resources such as `Microsoft.WinGet/Package` and `Microsoft.Windows/Registry`; the `Microsoft.Windows/WindowsPowerShell` adapter wraps legacy PowerShell DSC resources.

`PSDscResources/Script` requires a simple reliable `TestScript`, no native resource, reliable PATH in both scripts, and a concrete idempotency or `dependsOn` benefit. Scoop tools are handled after DSC by `Invoke-ScoopSetup`, never by a Script resource. Avoid duplicates, accidental pins, and commented-out resources; names are verb-noun without `nucleus*`.

Details, path examples, and module rules: `.agents/skills/nucleus-platform/references/winget-dsc.md`.

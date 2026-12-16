---
description: "Use when authoring or editing WinGet DSC configuration files."
name: "WinGet DSC Authoring"
applyTo: "src/hosts/Windows/**/*.yml, src/hosts/Windows/**/*.json"
---

# WinGet DSC authoring

`system/*.dsc.yml` applies to every user; `user/*.dsc.yml` is per user and listed in `dscConfigFiles` in `src/users/<username>/windows.json`. One file per subsystem; never mix concerns. `src/nucleus_windows/apply.py` applies files in order.

Each document is a DSC v3 configuration document: root `$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json` and a `resources:` list. Every entry carries a unique `name`, a fully qualified `type` (`Namespace/ResourceName`), and optional `metadata.description:` and `properties:`. Dependencies use resource-id expressions, as in `dependsOn: [ "[resourceId('Microsoft.Windows/Registry', 'wallpaperPath')]" ]`. The v0.2 keys `configurationVersion`, a root `properties:` wrapper, `resource:`, a root or resource-level `id:`, `settings:`, and `directives:` are rejected by `src/nucleus/dsc/document.py`.

Resource group order within a file: packages (`Microsoft.WinGet/Package`), system settings (`Microsoft.Windows.Settings/*`, `OpenDsc.Windows/OptionalFeature` through `Microsoft.Windows/WindowsPowerShell`), registry (`Microsoft.Windows/Registry`), environment (`Microsoft.Windows.Environment/*` through `Microsoft.Windows/WindowsPowerShell`), then script (`PSDscResources/Script` through `Microsoft.Windows/WindowsPowerShell`). Sort alphabetically, case-folded, inside each group by `properties.id` (packages) or `properties.valueName`/`name`; group integrity beats cross-type alphabetical order.

Use only `.yml` and `source: winget` on every package. Verify canonical WinGet ids with `winget search`; prefer named ids over Store-generated ones and document why when only a generated id exists. `src/hosts/Windows/system/winget-packages.json` is generated from `src/modules/core.nix`; regenerate with `install -m 644 "$(nix build --no-link --print-out-paths ./src#winget-packages)" src/hosts/Windows/system/winget-packages.json`, never hand-edit. It is an aarch64-darwin derivation: macOS step 3 compares bytes, nix-tests compares parsed entries and pins root-key order on POSIX. Prefer preview/canary channels (`AGENTS.md`); document exceptions in `metadata.description:`. Registry values use `valueData` typed by the registry kind (`DWord`, `String`, ...); env vars use the scope `env-variable-scope.instructions.md` assigns; use `%USERPROFILE%` for user home in values. Preserve visibility defaults; when reducing UI chrome, state the tradeoff and remaining access path in `metadata.description:`.

The DSC v3 engine is WinGet package `Microsoft.DSC` 3.3.0, run through `src/nucleus/dsc/engine.py` as `dsc config set --file <doc>` or `dsc config test --file <doc>`. `src/nucleus_windows/winget_configuration.py` applies each document after substituting the wallpaper token into a temporary copy, and `src/nucleus_windows/winget_dsc.py` injects lockfile WinGet pins and drops disabled packages. The engine package is pinned in `src/lockfiles/lockfile.json`, declared in `src/modules/core.nix` `managedPackages`, installed by Windows bootstrap through `NUCLEUS_DSC_VERSION` in `scripts/bootstrap.env` and `PROVISION_WINGET_IDS` in `src/nucleus_bootstrap/windows.py`, and confirmed by `ensureDscV3EngineIsInstalled` in `src/hosts/Windows/system/packages.dsc.yml`. DSC v3 has no documented auto-install of the PowerShell-adapter modules (`PSDscResources/Script`, `Microsoft.Windows.Settings/*`, `OpenDsc.Windows/*`) and bootstrap installs none, so a fresh-host `dsc resource list` or first apply is an owed proof that they resolve; provisioning them is owed work if they do not.

Prefer dot-sourced `src/platforms/Windows/modules/*.ps1` over `PSDscResources/Script`, which is valid only when `TestScript` is a simple reliable boolean, no native resource covers the state, PATH is guaranteed or prepended in both scripts, and it buys idempotency or `dependsOn`. DSC runs in a fresh session, so `~\.cargo\bin` and `~\scoop\shims` may be absent; skip the Script resource when PATH cannot be fixed reliably. Dot-source from `SetScript` with a repo-relative path anchored on `$PSScriptRoot`:

```powershell
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. "$repoRoot\src\platforms\Windows\modules\your-module.ps1"
Your-Function
```

Declarative resources already cover secrets, wallpaper, SSH bootstrap, VS Code extensions, git/SSH config, shell profiles, service lifecycle, `powercfg.exe`, and post-apply health checks. `cargo-cache` is managed by `Invoke-CargoBinstallSetup`, not DSC, with no WinGet id; `nucleus gc` skips pruning when absent.

Scoop installs user-space CLI tools with no WinGet id into `%USERPROFILE%\scoop\` without admin. `ScoopInstall` Script resource downloads the commit-pinned `ScoopInstaller/Install` script, checks SHA256, and keeps `Git.Git` as `dependsOn`. `Invoke-ScoopSetup` registers `fonts` and reconciles apps after DSC; never reconcile with `PSDscResources/Script` because `scoop` is absent from DSC PATH. Tools missing from WinGet and public buckets get `src/modules/scoop-manifests/<name>.json` plus `bucket: "nucleus"` in `desired.json`; manifests follow Scoop's published spec, NSIS installers use `installer.script` with `/S`, `$schema` points at Scoop's schema for step 7, and installs guard with `Test-Path` on the shim, not `Get-Command`. `Invoke-CargoBinstallSetup.ps1` handles `cargo-cache` and `pay-respects`, keeping `~\.config\nucleus\cargo-binstall-packages.json`, using `cargo binstall --no-confirm` and `cargo uninstall`.

Windows imperative recovery rules are in `cross-host-feature-parity.md#windows-imperative-recovery`.

Dry run with `dsc config test --file .\src\hosts\Windows\system\<name>.dsc.yml` and the same for `user\`; full apply runs elevated through `nucleus-apply`.

Avoid duplicate entries (`system/packages.dsc.yml` is the WinGet baseline), hard-coded versions unless pinning, and commented-out resources. PowerShell functions are verb-noun and descriptive, with no `nucleus*` prefix unless disambiguation requires it (`Sync-WallpaperInventory`, not `Sync-NucleusWallpapers`).

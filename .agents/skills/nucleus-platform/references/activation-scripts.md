---
description: "Use when adding, renaming, or reviewing activation entries or scripts."
name: "Activation Script Conventions"
applyTo: "src/nucleus/**/*.nix, src/nucleus_*/**/*.nix, src/nucleus_*/host/**/services/*.nix, src/nucleus_utils/shell/**/*.sh, src/nucleus_utils/terminal-activations.nix, src/nucleus_windows/entry.py, src/nucleus_windows/system_misc.py"
---

# Activation scripts and naming

## Naming

`home.activation.*`, `system.activationScripts.*`, and `nucleus.terminalActivations.*` entries are lowerCamelCase and verb-first (`provisionDevRepos`, `mergeObsidianJson`). Add the host prefix for OS-specific entries (`macosConfigureFinderSidebar`, `nixosLaunchNvim`), none for cross-platform ones (`cloudDrivesSetup`, `waitForSopsSecrets`). No `nucleus-` prefix. Symlink `protect`/`unprotect` follows the same rule (`home.activation.macosProtectIcloudDownloadsSymlink`).

Exempt names only: generated `config-utils.nix` names (`unprotectSymlink_*`, `protectSymlink_*`, `mergeConfig_*`), Home Manager built-ins (`linkGeneration`, `writeBoundary`, `checkLinkTargets`, `setupLaunchAgents`, `installPackages`, `preActivation`, `extraActivation`, `postActivation`, `checkFilesChanged`, `onFilesChange`), upstream `hermesAgentSetup`, and sops-nix `sops-nix`. Do not exempt a nucleus-owned key.

`entryAfter [...]` and `entryBefore [...]` take exact keys or framework-provided names; shared dependency names live in `src/nucleus/config/activation-dag.nix`. The PowerShell/stage mapping is in `cross-host-feature-parity.instructions.md`. Rename references everywhere: docs, comments, echo messages, script headers.

nix-darwin honors only `preActivation`, `extraActivation`, and `postActivation`; custom `system.activationScripts` names are evaluated but never called. Each fragment carries a header naming its owning module:

```nix
# Fragment from src/nucleus/posix/gnupg.nix
system.activationScripts.postActivation.text = lib.mkAfter ''
  ...fragment body...
'';
```

## Bundle architecture

`src/nucleus/config/script-tree.nix` builds `nucleus-script-tree`, copying each package named in `pythonModules` into `$out/src/<package>`. Each listed package is copied whole and imports resolve only against what was copied, so a caller lists its package plus every in-repository package its modules import transitively, enforced by `tests/test_package_registration.py::test_script_tree_bundles_are_import_closed`; host and platform trees are compiled from the live checkout and are never bundled. `$out/src` is the `PYTHONPATH` root for a bundled Python module, and each package owns its shell, config, and harness payloads.

Callers bind the tree with `pkgs.callPackage ../nucleus/config/script-tree.nix { pythonModules = [ "nucleus_macos" ]; }` (or `{ }` when the tree needs no package), never a hardcoded store path. Activation calls the built command:

```nix
home.activation.someStep = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
  "${nucleusApps.nucleus}/bin/nucleus" utils symlinks seed-writable \
    "<target>" \
    "<repo-rel-path>"
'';
```

A step with no nucleus subcommand runs its own package from the bundle: `PYTHONPATH="${activationBundle}/src" "${pkgs.python3}/bin/python" -m nucleus_macos services_menu ...`. Use `lib.escapeShellArg` for shell single-quoted values and `builtins.toJSON` for structured data as one quoted argument. Double-quote store paths; `$HOME` survives Nix `''` strings. Use `${...}` interpolation, never `+`, in any script-producing expression. Pure inline is the sole exception: at most 3 lines, no conditionals, loops, or external tools.

Nautilus launchers use `pkgs.writeNucleusShellApplication` with a default `nucleus-${name}` binary and a one-line `exec` body. System daemons invoke the built nucleus binary directly.

## Script conventions

The approved shell payload inventory is in `.agents/instructions/nucleus-apps.instructions.md`. Start with `set -euo pipefail` except where failure is the point. Hard-error on required-op failure (`die`/`error` then `exit 1`, PowerShell `Write-Error` then `throw`); `warn` and continue is banned for required work (`output-handling.instructions.md`). Always define `SCRIPT_DIR`; never reference `$REPO_ROOT`, `${repoRoot}`, or a hardcoded path at runtime. Prefix variables per script. No `main()`; scripts run top to bottom.

## Prohibited patterns

`builtins.readFile` and `builtins.replaceStrings` inside activation bodies (pure inline contains neither); string concatenation in script-producing expressions; `__TOKEN__` in activation bodies or env vars as a data shim; `$REPO_ROOT` at runtime in an activation step; a wrapper that only sources a lib and calls functions (call `nucleus utils symlinks <verb>` directly); an outer string wrapping an invocation; inline Python in an activation block. Every exception needs an inline `# WHY:` stating the technical constraint.

## Terminal activations

`nucleus.terminalActivations` is a last resort. All three must hold: the command needs the user's terminal context for macOS TCC grants that the `darwin-rebuild switch` sudo tree loses, no declarative or activation alternative exists, and the call site carries `# WHY: terminal-activations (last resort):`. Non-TCC work runs as a regular Nix or Home Manager activation entry. A non-macOS host needs an equally compelling documented reason.

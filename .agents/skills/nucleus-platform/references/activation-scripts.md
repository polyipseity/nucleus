---
description: "Use when adding, renaming, or reviewing activation entries or scripts."
name: "Activation Script Conventions"
applyTo: "src/nucleus/**/*.nix, src/nucleus_*/**/*.nix, src/nucleus_*/host/**/services/*.nix, src/nucleus_utils/shell/**/*.sh, src/nucleus_windows/entry.py, src/nucleus_windows/system_misc.py"
---

# Activation scripts and naming

## Naming

`home.activation.*` and `system.activationScripts.*` entries are lowerCamelCase and verb-first (`provisionDevRepos`, `mergeObsidianJson`). Add the host prefix for OS-specific entries (`macosConfigureFinderSidebar`, `nixosLaunchNvim`), none for cross-platform ones (`cloudDrivesSetup`, `waitForSopsSecrets`). No `nucleus-` prefix. Symlink `protect`/`unprotect` follows the same rule (`home.activation.macosProtectIcloudDownloadsSymlink`).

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

## Post-activation user jobs

Post-activation user jobs are a last resort, and they run after the rebuild in the operator's own session, where macOS Full Disk Access and the PassKit daemon allow writes the `darwin-rebuild switch` sudo tree loses. All three must hold: the step needs that live user session, no declarative or activation alternative exists, and a non-empty declaration carries `# WHY post-activation user jobs (last resort):`. The owning platform package declares its ordered `Job` tuple in `src/nucleus_<platform>/post_activation.py` (`name`, `module`, `args`), and `nucleus.core.post_activation.run` runs each as `python -m <package> <module> <args...>` under the label `post-activation-user-jobs:`, with a closed stdin, the terminal repaired afterwards, and one error naming every job that exited non-zero. Two jobs sharing a name fail before any job runs. A failed job does not stop the list: the apply still runs its hooks, CA trust, and post-apply tail, then fails naming the jobs (a failing post-apply tail reports its own error first).

Windows declares an empty `JOBS` tuple because its apply already runs as the logged-in user, so no step needs deferring; a Windows job also needs the `python -m nucleus_windows <module>` dispatcher in `src/nucleus_windows/__main__.py`. NixOS declares one too, because its activation hooks already write the per-user payload as root inside `nixos-rebuild switch` and no NixOS setting nucleus deploys is a `defaults` domain a root process tree is denied.

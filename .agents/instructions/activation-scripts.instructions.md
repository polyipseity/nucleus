---
description: "Use when adding, renaming, or reviewing activation entries or scripts."
name: "Activation Script Conventions"
applyTo: "src/nucleus/**/*.nix, src/nucleus_*/**/*.nix, src/nucleus_*/host/**/services/*.nix, src/nucleus_utils/shell/**/*.sh, src/nucleus_utils/terminal-activations.nix, src/nucleus_windows/entry.py, src/nucleus_windows/system_misc.py"
---

# Activation scripts and naming

Activation keys (`home.activation.*`, `system.activationScripts.*`, `nucleus.terminalActivations.*`) are lowerCamelCase and verb-first, with a `macos`/`nixos` prefix when OS-specific and none when cross-platform. Never use `nucleus-`. Script filenames stay kebab-case. Exempt names are generated `config-utils.nix` names, listed Home Manager built-ins, upstream `hermesAgentSetup`, and `sops-nix`; no nucleus-owned key is exempt. `entryAfter`/`entryBefore` use exact keys from `src/nucleus/config/activation-dag.nix`. Step 12 enforces the casing, the prefix, and the macOS-only name rule.

nix-darwin runs only `preActivation`, `extraActivation`, and `postActivation`; any other name is ignored. NixOS orders activation alphabetically, not by dependency, so a step that must follow another is placed with `lib.mkBefore`/`lib.mkAfter` (see `src/nucleus_nixos/host/activation.nix`). Each fragment carries an owning-module header.

An activation body is shell text in the Nix file, and an imperative step in it calls the built command: `"${nucleusApps.nucleus}/bin/nucleus" apply internal macos <step>` or another subcommand. The store path is the invocation, and a bare `nucleus` name is only for a warn-only probe guarded by `command -v`; the package carries its own Python environment and runtime inputs. Pass values as positional args, quoted with `lib.escapeShellArg` or `builtins.toJSON`. A layout that has to be written as shell text comes from a pure helper in `src/nucleus/config/` (`nucleus-roots.nix`) interpolated once, so it has one definition. A Python step that is not a nucleus subcommand runs from `src/nucleus/config/script-tree.nix` with `PYTHONPATH` at the bundle's `$out/src`, and `pythonModules` names its package plus every in-repository package its modules import transitively, since the tree copies each named package whole and imports resolve only against what it copied; `tests/test_package_registration.py::test_script_tree_bundles_are_import_closed` enforces that closure.

Prohibited: `readFile` or `replaceStrings` in activation bodies (except inline pure blocks of at most 3 lines with no loops, conditionals, or tools), `+` concatenation in script-producing expressions, tokens in activation bodies, `$REPO_ROOT` at runtime, wrapper-only sourcing scripts, and inline Python. Exceptions need inline `# WHY:`.

`nucleus.terminalActivations` needs TCC-sensitive terminal context, no alternative, and `# WHY: terminal-activations (last resort):`; it serialises to a manifest that `src/nucleus_apply/terminal.py` runs from the operator's terminal. Details: `.agents/skills/nucleus-platform/references/activation-scripts.md`.

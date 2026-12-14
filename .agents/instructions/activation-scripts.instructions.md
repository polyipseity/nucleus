---
description: "Use when adding, renaming, or reviewing activation entries or scripts."
name: "Activation Script Conventions"
applyTo: "src/modules/**/*.nix, src/hosts/**/*.nix, src/hosts/**/services/*.nix, src/scripts/**/*.sh, src/modules/terminal-activations.nix, src/nucleus_windows/entry.py, src/nucleus_windows/system_misc.py"
---

# Activation scripts and naming

Activation keys (`home.activation.*`, `system.activationScripts.*`, `nucleus.terminalActivations.*`) are lowerCamelCase and verb-first, with a `macos`/`nixos` prefix when OS-specific and none when cross-platform. Never use `nucleus-`. Script filenames stay kebab-case. Exempt names are generated `config-utils.nix` names, listed Home Manager built-ins, upstream `hermesAgentSetup`, and `sops-nix`; no nucleus-owned key is exempt. `entryAfter`/`entryBefore` use exact keys from `src/modules/lib/activation-dag.nix`. Step 12 enforces the casing, the prefix, and the macOS-only name rule.

nix-darwin runs only `preActivation`, `extraActivation`, and `postActivation`; any other name is ignored. NixOS orders activation alphabetically, not by dependency, so a step that must follow another is placed with `lib.mkBefore`/`lib.mkAfter` (see `src/hosts/NixOS/activation.nix`). Each fragment carries an owning-module header.

An activation body is shell text in the Nix file, and an imperative step in it calls a built app: `"${nucleusApps.nucleus-macos}/bin/nucleus-macos" <subcommand> <args>`. The store path is the invocation, and a bare `nucleus-*` name is only for a warn-only probe guarded by `command -v`; the app carries its own Python environment and runtime inputs. Pass values as positional args, quoted with `lib.escapeShellArg` or `builtins.toJSON`. A layout that has to be written as shell text comes from a pure helper in `src/modules/lib/` (`nucleus-roots.nix`) interpolated once, so it has one definition. Payload that is not a command (a Python helper, a shell shim) comes from `src/modules/lib/script-tree.nix`, whose `$out/` is the repo root.

Prohibited: `readFile` or `replaceStrings` in activation bodies (except inline pure blocks of at most 3 lines with no loops, conditionals, or tools), `+` concatenation in script-producing expressions, tokens in bundle scripts, `$REPO_ROOT` at runtime, wrapper-only sourcing scripts, and inline Python. Exceptions need inline `# WHY:`.

`nucleus.terminalActivations` needs TCC-sensitive terminal context, no alternative, and `# WHY: terminal-activations (last resort):`; it serialises to a manifest that `src/nucleus_apply/terminal.py` runs from the operator's terminal. Details: `.agents/skills/nucleus-platform/references/activation-scripts.md`.

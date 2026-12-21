---
description: "Use when authoring or editing Nix files in src/."
name: "Nix Authoring"
applyTo: "src/**/*.nix, src/modules/**/*.nix, src/nucleus_*/**/*.nix"
---

# Nix authoring

## Upstream workarounds registry: .agents/instructions/upstream-workarounds.instructions.md

Every flake input follows nixpkgs; keep `username` and system strings in the top `let`; `allowUnfree` only in `mkPkgs`; run `nix flake lock` from `src/` after input changes; no `builtins.fetchTarball` for pinned inputs. Every host imports `../../nucleus/core/default.nix`; POSIX hosts import `../../nucleus/posix` but not `posix/security.nix`, which NixOS imports directly. Keep drivers and kernel args in host files, `system.stateVersion` at bootstrap value, and real `hardware-configuration.nix` after first install.

Guard NixOS and `home.*` options with `lib.mkIf`; no module-level `with pkgs;`; `home.file` uses `lib.optionalAttrs` plus `builtins.pathExists`; defaults only when obvious. Every `.nix` file in a directory is `default.nix`, with no file beside a same-named directory (step 12).

Use `pkgs.writeNucleusShellApplication`, not `writeShellApplication`, except with `# WHY:`. It writes a wrapper shell script at `$out/bin/<binary>` (default `nucleus-<name>`) and links its script tree at `$out/src`; `text` is the wrapper body, `extraEnv` exports shared values, `runtimeInputs` adds binaries to PATH, and `pythonModules` lists the Python packages copied beside `src/scripts` for imports. Activation blocks never source `src/scripts/lib/` directly: call the built `nucleus` binary or a bundled Python module. Where `builtins.readFile` plus `builtins.replaceStrings` renders a template, use `__UPPERCASE_WITH_DOUBLE_UNDERSCORES__` tokens and keep token text out of comments. Step 11 rejects bare external commands.

Extract real logic, dispatch, daemons, and runtime imperative work into Python packages under `src/nucleus_*/`; keep Nix-expression loops and snippets under 10 lines inline. Libraries hold only definitions. Artifact provisions pin `url` plus SRI `hash` in `src/lockfiles/lockfile.json`, fetch with `pkgs.fetchurl`, and pass the store path to a copy or unpack script that asserts source and target bytes. No `curl` inside activation scripts: a failed fetch or hash check must fail the build before activation. Repair a corrupt artifact by rerunning that hash-verified provision, never by patching managed bytes in place. nixpkgs has no Xcode shims, so use the managed `apple-sdk-*` modules. Validate with `nix-instantiate --parse`, `nix flake check`, and `nucleus gc` cleanup; use `--replace-fail`, not deprecated `--replace-warn`.

Details: `.agents/skills/nucleus-platform/references/nix-authoring.md`.

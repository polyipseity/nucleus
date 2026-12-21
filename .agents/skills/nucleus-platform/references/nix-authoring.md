---
description: "Use when authoring or editing Nix files in src/."
name: "Nix Authoring"
applyTo: "src/**/*.nix, src/modules/**/*.nix, src/nucleus_*/**/*.nix"
---

# Nix authoring

## Upstream workarounds registry: .agents/instructions/upstream-workarounds.instructions.md

Every input follows nixpkgs (`inputs.<name>.follows = "nixpkgs"`). Keep `username` and system strings in the top `let` of `flake.nix`; `config.allowUnfree = true` only in `mkPkgs`. Run `nix flake lock` from `src/` after input changes; `builtins.fetchTarball` is banned for pinned inputs.

Every host module imports `../../nucleus/core/default.nix`. Both POSIX hosts import `../../nucleus/posix`; `posix/security.nix` stays out because `security.sudo` is NixOS-only and the NixOS host imports it. Drivers, hardware, and kernel args stay in host files; shared modules declare options instead of `src/nucleus_*/host/` paths. Keep `system.stateVersion` at bootstrap value and never auto-bump. Replace stubs with `hardware-configuration.nix` from `nixos-generate-config` after first install.

Guard NixOS-only options with `lib.mkIf` on `options ? environment`, and `home.*` options similarly. No module-level `with pkgs;`; use `lib.optionalAttrs` plus `builtins.pathExists` for `home.file`. No implicit defaults, auto-derived paths, or compatibility code; `lib.mkOption` defaults only when obvious (`false`, `[ ]`). Examples use `admin` and `guest`. Every `.nix` file in a directory is `default.nix`, and none sits beside a same-named directory (step 12 `run_nix_file_structure`). A module with data lives in that directory as `default.nix` and reaches data relatively (`workflowsDir = ..;`).

Use `pkgs.writeNucleusShellApplication`, never `pkgs.writeShellApplication`, except for a real technical constraint with `# WHY:`. It writes the wrapper at `$out/bin/<binary>` (default `nucleus-<name>`) and links a script tree at `$out/src` containing `src/scripts/` plus the packages named in `pythonModules`. `text` is the wrapper body, `extraEnv` injects shell-escaped values, `runtimeInputs` supplies binaries on PATH, and `binary` overrides the launcher filename (Nautilus scripts keep the default). Launchers delegate to the built `nucleus` binary rather than embedding logic.

Activation blocks never source `src/scripts/lib/` directly: call the built `nucleus` binary or a bundled Python module. A standalone side-effect script may call `readFile`; where `builtins.readFile` plus `builtins.replaceStrings` renders a template, substitute `__UPPERCASE_WITH_DOUBLE_UNDERSCORES__` tokens, never shell vars before invocation; comments must not contain tokens because every occurrence is rewritten. Step 11 rejects bare external commands: pass store paths as args or prepend `PATH` deliberately. Other rules: `activation-scripts.instructions.md` and `embedded-content.instructions.md`.

Extract real logic, dispatch, daemons, and runtime imperative work (SOPS, API, polling) into Python packages under `src/nucleus_*/`. Keep inline loops that are the Nix expression (`lib.concatMapStrings`) and snippets under 10 lines with Nix references. Libraries (`src/scripts/lib/`) hold only definitions: no top-level effects, no tokens, no Nix `readFile`. A lib under 20 lines with one caller belongs inline. Shared shell guards stay in `src/scripts/lib/`.

Verified fetch shape: pin `url` plus SRI `hash` in `src/lockfiles/lockfile.json`, fetch with `pkgs.fetchurl`, and hand the store path to a copy or unpack script that asserts source and target bytes. `curl` in an activation script is rejected by step 12; a failed fetch or hash check must fail the build before activation. The qmd, DeepFilterNet, whisper, and NLTK provisions all follow this shape. On Windows, which has no Nix activation, read the same lockfile pin and verify the download hash before use.

To repair a corrupt provisioned artifact, rerun the provision. The hash-verified fetch is the repair mechanism: on POSIX the locked `pkgs.fetchurl` output is re-fetched and re-copied by the same activation step; on Windows the `src/nucleus_windows/` provision module re-downloads from the same lockfile pin and checks the SRI before replacing the file. Do not patch a partial artifact in place, hand-edit managed bytes, or delete the hash check to make the error go away. A missing or drifted marker is a rerun of the provision, not a partial patch.

nixpkgs ships no Xcode shims: `src/nucleus_macos/apple-sdk-tools.nix` maps xcrun names (quote `+` names such as `"c++"`, `"clang++"`, `"flex++"`, `"c++filt"`), `src/nucleus_macos/apple-sdk-enhanced.nix` merges, `src/nucleus/config/env-secrets.nix` sets `DEVELOPER_DIR`/`SDKROOT`, and `src/nucleus_macos/host/activation.nix` hands `extraActivation` to `src/nucleus_apply/activation.py`, which runs `nucleus_macos.remove_command_line_tools` before `xcode-select --switch`.

Validate with `nix-instantiate --parse <file>`, `nix flake check` from `src/`, and `nix flake lock` first when needed. Remove `result` and `result-*` with `nucleus gc`; never commit them or `*.drv`. Do not duplicate option lists or guess third-party behavior; read source or docs. `substituteInPlace --replace` is deprecated and silently maps to `--replace-warn`; use `--replace-fail`.

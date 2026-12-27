# Project guidelines

Inspect the tree before assuming files, tests, or commands. Keep this file short: file rules in `.agents/instructions/*.instructions.md`, workflows in `.agents/prompts/*.prompt.md`, project skills in `.agents/skills/<skill>/`, and user skills in `src/users/default/agents/skills/<skill>/`. No `docs/`; never add `.github/copilot-instructions.md`.

## Repository shape

- `src/`: `flake.nix` beside `flake.lock`, `users/`, `lockfiles/`, `secrets/`, and the one `nucleus` command's packages (`src/nucleus/` shared core and entry points, `src/nucleus_<name>/` per command and platform implementation).
- `src/nucleus_macos/`, `src/nucleus_nixos/`, `src/nucleus_windows/`: per-platform packages; each carries `host/` (host deployment: MacBook and NixOS flake configs, Windows DSC YAML, host scripts and manuals) and `platform/` (shared Home Manager modules, activation scripts, and platform payloads). Hosts: `MacBook`, `NixOS`, `Windows`. Platform keys: `macOS`, `NixOS`, `Windows` (`host-platform-registry.json`).
- `src/nucleus/`: shared cross-host Nix plumbing (`home.nix`, `core/default.nix`, `environment/`, `posix/`, `config/`, `users/`). Each `src/nucleus_*/` package owns its Nix modules and configs; machine-wide singletons with host variants live in `src/nucleus/config/` and `src/nucleus_*/configs/`, and per-user overlays live in `src/users/`. See `user-config-placement.instructions.md`, `app-config-policy.instructions.md`.
- `src/users/`: registry JSON (`<username>/<domain>.json` with `default/` and co-located schemas), per-user app trees, assembly via `src/nucleus/users/registry.nix` and `nucleus/core/users.py`. Deep merge with `lib.recursiveUpdate`; arrays replace wholesale.
- `scripts/`: the bootstrap pair, `apply.py`, the PSScriptAnalyzer settings, and `prek_hooks.py`. Approved payload that runs as a file lives inside its owning package under `src/nucleus_utils/`: `shell/` (guards, shims, profile templates), `configs/` (shared data and templates), and `harness/` (filter and decision schema). See `script-authoring.instructions.md`, `nucleus-apps.instructions.md`.
- `tests/src/` mirrors `src/` literally for Python, Nix and TypeScript tests and `tests/scripts/` mirrors `scripts/`; the `tests/` root holds shared helpers (`conftest.py`, `lib.nix`, `scripts_support.py`), `tests/fixtures/` and cross-repo meta-tests, and never couples to real users (`testing.instructions.md`).
- `opencode.jsonc` registers `.agents/instructions/**/*.instructions.md`, `.agents/skills/`, and `src/users/default/agents/skills`; `.opencode/commands/` mirrors `.agents/prompts/`. Automation in `.github/`; formatting in `.editorconfig`, `.gitattributes`, `.markdownlint.jsonc`, `.agents/.markdownlint.jsonc`.

## Build and validation

- Discover commands in the repo. See `tooling-and-validation.instructions.md`.
- `nucleus test` is the repository test command (`repo test`) and includes the `pytest` step; run `pytest` directly only for focused iteration (`testing.instructions.md`).
- Instruction byte cap: `AGENTS.md` plus direct regular files under `.agents/instructions/` is graded: over 95,000 bytes is INFO (passes), over 99,000 is WARNING (passes), over 100,000 is ERROR (fails), and missing files are ERROR.
- A missing tool hard-fails and never skips (`tooling-and-validation.instructions.md`).
- Every JSON and YAML data file needs inline `$schema` pointing at its co-located schema. JSONC with an embedded one is exempt.
- `cargo-nextest` is the managed Rust runner; limits in `src/users/default/nextest/config.toml`.
- One `nucleus` package (`mkNucleusPackage` in `src/flake.nix`) carries every command, and `src/nucleus_check/completions/nucleus-apps.json` holds `["nucleus"]`; checks compare it byte-for-byte. There is no per-command package or flake app.
- `nucleus <command>` dispatches through `nucleus.commands` entry points (`pyproject.toml`, `src/nucleus/__init__.py`), with each command declaring its `CommandSpec` in `src/nucleus/core/cli.py`. Global flags come before the command, every token after it belongs to the command, and an undeclared flag is a usage error (exit 2). Add a subcommand inside an existing package or register a new `src/nucleus_<name>/` package and regenerate completions.
- `nucleus bootstrap` converges the pinned deps only and never depends on apply; `nucleus bootstrap apply` converges them, then hands off to `scripts/apply.py`. Tokens after `apply` belong to it.
- `nucleus apply` prints stage lines by default and writes one per-run log; `--verbose[=<stage>...]` selects streaming stages, and a failure summary names the failed operation and log path.
- Nix is unavailable on Windows: keep Nix changes small and isolated, lean on CI.
- Temporary nixpkgs overrides use `nixpkgs-next` or a local recipe in `src/nucleus_packages/nixpkgs-overrides.nix`; see `nixpkgs-overrides.instructions.md`.

## Core conventions

- Prefer declarative state.
- Config deployment priority: writable symlink > read-only > merge > runtime direct read (`app-config-policy.instructions.md`). Deviations need a code comment.
- Git scope: "global" is `git --system`, "user" is `git --global`; never use "global" for `--global` (`git-scope-terminology.instructions.md`).
- Same capability on every host. Command logic is Python in `src/nucleus/` and `src/nucleus_<name>/`; shell stays for approved shims and host-specific payloads, never bash on Windows. Parity across all three hosts comes first (`cross-host-feature-parity.instructions.md`).
- Centralize daemon and service restarts per OS; restart each daemon at most once per activation.
- Services are persistent daemons by default; firing policy is in `.agents/skills/nucleus-service/references/service-firing-policy.md`.
- `lockfile.json` must not duplicate `flake.lock`; `suggestions.vscode` is the sole exception. See `lockfile-enforcement.instructions.md`.
- Sort unordered lists alphabetically; preserve semantic or load order. Service lists stay hand-written in declared order (alphabetical by name, PDF presets quality-descending), never auto-sorted.
- Sentence case for user-facing labels (`documentation.instructions.md`). YAML uses `.yml`, except required `.sops.yaml`.
- Prefer preview, beta, or canary; stable needs `# WHY:`.
- Do not hide meaningful errors (`2>/dev/null`, `|| true`, `-ErrorAction SilentlyContinue`) unless expected, justified, and still checked.
- Pause below 1% free space or on out-of-space error; search only inside the task target (`resource-boundaries.instructions.md`).
- Output: `output-handling.instructions.md`. Annotations: `comment-annotations.instructions.md`. Privileges: hard error in `src/`, escalation in `scripts/` (`script-authoring.instructions.md`). Packages: `package-installation-scope.instructions.md`. Host scope: `host-filesystem-scope.instructions.md`. Tests: `testing.instructions.md`. Runner: `step-runner.instructions.md` (live source-labelled streaming), whose steps live in `src/nucleus_check/` and `src/nucleus_test/`.
- Shared state flows through the immutable step context (`nucleus/core/context.py`), never ambient scope.

## Directory roots

- At most two native roots per host, one USER and one SYSTEM. Each user gets `~/.nucleus` (`%USERPROFILE%\.nucleus`) with `user`/`system` symlinks; `clouds`, `dev`, `Downloads` stay as-is.
- macOS: USER `~/Library/Application Support/nucleus`, SYSTEM `/Library/Application Support/nucleus`. NixOS: USER `~/.local/share/nucleus`, SYSTEM `/var/lib/nucleus`. Windows: USER `%LOCALAPPDATA%\nucleus`, SYSTEM `%ProgramData%\nucleus`.
- Code references only roots. Services write `<root>/logs`, `<root>/state`, `<root>/config`, `<root>/run`, `<root>/caddy`; activation creates root-to-conventional links, never service code.
- Symlinks: `~/.nucleus` → roots → conventional targets, never reversed. `~/.nucleus` is not a data root and services never write there.
- Not roots: `/usr/local/*`, `/nix`, `%USERPROFILE%\.agents`, `/run/secrets`, `C:\ProgramData\ssh`, scheduled-task registry env vars, `/etc/nucleus/bin`.

## Boundaries and invariants

"Only plan", "only research", "do not edit files" lock the turn: no edits, file creation, implementation commands, or `/implement-plan`; only the session-memory plan file is exempt. Owner triggers live in user-scope `standing-orders.instructions.md` from `src/users/default/agents/instructions/`; read it before the first tool call. A boundary locks until lifted, forbids repository writes, makes git opt-in per operation, and batches questions into the final report.

- No shims, deprecation layers, migration glue, aliases, fallbacks, or compat wrappers. Rename, restructure, or remove in one commit and fix downstream consumers then. If a compat layer is unavoidable, keep it smaller and local.
- No migration logic in permanent code: update references in the breaking commit, run host cleanup before merging, and keep one-off steps out of the repo.
- `MANUAL.md` is ongoing operations only, never migration runbooks.
- macOS lock hardening stays on (`askForPassword = true`, `askForPasswordDelay = 0`); Windows DSC keeps `LongPathsEnabled = 1`.
- Manual host instructions stay as activation-tail output; dev-repo provisioning follows secrets and key materialization on POSIX and Windows.
- Wallpapers come from managed decrypted assets, never ad-hoc local files.
- SOPS recipients stay real and shared; rewrap with `sops updatekeys` after recipient changes. A missing Jellyfin admin token is a hard error, not a gating case.
- Verify target paths and list files before edits; check imports, `readFile`, and dot-sourcing when adding fragments. Map all cross-references before editing.
- Keep reusable Windows logic in `src/nucleus_windows/` and `src/nucleus_windows/apply.py` orchestration-focused.
- Root `.gitignore` is a hard invariant: never edit, stage, or remove it; escalate. User-scope ignore files symlink to `~/.config/git/ignore`; other `.gitignore` files need explicit request. Remove build pollution immediately.

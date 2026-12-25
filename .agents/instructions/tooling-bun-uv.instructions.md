---
description: "Use when editing pyproject.toml, prek.toml, CI workflows, commitlint config, or dependency automation. Preserves UV-first tooling contracts and lockfile-safe workflows."
name: "UV and Tooling Contracts"
applyTo: "pyproject.toml, prek.toml, opencode.jsonc, .commitlintrc.mjs, .github/workflows/**/*.yml, .github/dependabot.yml, src/flake.nix, src/nucleus/config/python-env.nix, src/nucleus/config/script-tree.nix"
---

# UV and Tooling Contracts

- Preserve the UV-first workflow for install/test/build and local hooks.
- Keep version constraints intentional:
    - `requires-python = ">=3.14.0"`
    - `[tool.uv].required-version = ">=0.11.0"`
- Keep CI commands in `.github/workflows/ci.yml` aligned with repository policy:
    - `uv sync --locked`
    - `uv run --locked pytest`
    - `uv run --locked rumdl check`
    - `uv run --locked ruff check`
    - `uv run --locked ruff format --check`
    - `uv run --locked ty check`
    - `uv build`
- Prefer `uv run --locked ...` for Python lint/format/test commands.
- The workflow's `uv run --locked pytest` is the early pre-provision subset, not the repository test; `nucleus test` is the repository test and its `pytest` step runs the full suite.
- Python reaches the host through Nix, never through a second entry point: `mkNucleusPackage` (`src/flake.nix`) defines the single `nucleus` package through `writeNucleusShellApplication`, which writes one `$out/bin/nucleus` from a one-line `exec python -c` body dispatching through `nucleus.store`, an `$out/src` symlink to `src/nucleus/config/script-tree.nix` carrying only the packages `pythonModules` names, and the `runtimeInputs` binaries. `src/nucleus/config/python-env.nix` is the one interpreter environment that package uses.
- Keep commit-message conventions compatible with `.commitlintrc.mjs` (`@commitlint/config-conventional`).
- When changing dependency config, ensure `uv.lock` stays in sync and `dependabot.yml` remains accurate.
- Keep `opencode.jsonc` instruction/skill paths valid when moving directories.
- If Bun or other JS orchestration is introduced later, update `AGENTS.md` and this instruction intentionally instead of assuming it is always present.

---
description: "Use when changes need test coverage, or authoring a check or test that reads source text."
name: "Testing Guidelines"
applyTo: "tests/**, src/nucleus_windows/host/**/*.yml, src/nucleus_windows/**/*.py, src/nucleus_check/**, src/nucleus_test/**, .github/workflows/**"
---

# Testing guidelines

Every feature or breaking change needs tests. Tests mirror `src/` literally under `tests/src/` (`tests/src/nucleus/core/test_flags.py` mirrors `src/nucleus/core/flags.py`) and `scripts/` under `tests/scripts/` (`tests/scripts/test_apply.py` mirrors `scripts/apply.py`); the `tests/` root holds shared helpers, `tests/fixtures/` and cross-repo meta-tests only, and `tests/test_test_layout.py` enforces the mirrors and root allowlist. Nix tests follow the same mirror and need Nix, so Windows skips them and the system config evaluation, which also needs the materialized machine age key. `nucleus check` collects every failure by default and accepts `--fail-fast`. `nucleus test` fails fast by default and accepts `--no-fail-fast`. CI passes `--no-fail-fast` to both the check and test runs.

Nix tests must force evaluation with `builtins.seq (builtins.deepSeq <tests> null)` or `builtins.all`; counting-only tests are green with zero tests run. No test references a real production user; use `tests/fixtures/user-registry/` with `test-user`, `src/users/default/` only for baseline reads, or a selector's `repo_root` argument. `tests/src/nucleus/posix/posix-module-imports-tests.nix` catches dropped modules from `src/nucleus/posix/`.

Pytest suites run through `uv run --locked pytest`, the `pytest` test step. `tests/scripts_support.py` holds the shared subprocess and tool helpers (`capture`, `require_tool`, `project_python`, `nucleus_command`); a missing tool fails the test rather than skipping, `pytest.mark.skipif` is for inherently host-specific behavior only with a stated reason, and subprocess assertions inspect exit status and output explicitly.

CI runs `uv run --locked pytest` on all three hosts. The early gate lists each external-tool suite by explicit file path because it has not provisioned those tools: `--ignore=tests/src/...` and `--ignore=tests/scripts/...` entries and explicit root `--ignore=tests/test_<name>.py` files. The workflow names each file; no glob exists. Add a new external-tool suite there by its explicit `tests/...` path, and the full `nucleus test` run runs them after provisioning. Nix tests and Nix-dependent test steps skip Windows. Windows-only Python behavior needs a platform-gated test under `tests/src/` or an in-seam fixture.

Assertions must discriminate and be confirmed by breaking the behavior. A text-only check needs all four: no behavioral point, structural match, actionable failure, no duplicate enforcement.

Validation: `uv run --locked pytest`; `uv run --locked pytest tests/src/nucleus/core/test_flags.py` for one mirrored file; `uv run --locked pytest tests/test_test_layout.py` for the layout guard; `env -u VIRTUAL_ENV uv run --locked pytest` when the shell exports a stale `VIRTUAL_ENV`; `uv run --locked nucleus test --only-steps=nix-tests`; `nix run ./src#nucleus -- check`; `nix run ./src#nucleus -- test --no-fail-fast`; `uv run --locked nucleus check --no-fail-fast`; `uv run --locked nucleus test --no-fail-fast`; `uv run --locked nucleus check --only-steps=02 --scoped <file.ps1>`; `uv run --locked nucleus test --only-steps=powershell-lint-test`; and `nix-instantiate --eval --strict tests/src/<package>/<file>.nix`. Details: `.agents/skills/nucleus-platform/references/testing.md`.

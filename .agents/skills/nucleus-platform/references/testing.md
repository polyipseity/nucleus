---
description: "Use when changes need test coverage, or authoring a check or test that reads source text."
name: "Testing Guidelines"
applyTo: "tests/**, src/nucleus_windows/host/**/*.yml, src/nucleus_windows/**/*.py, src/nucleus_check/**, src/nucleus_test/**, .github/workflows/**"
---

# Testing guidelines

`nucleus check` collects every failure by default and accepts `--fail-fast`. `nucleus test` fails fast by default and accepts `--no-fail-fast`. CI passes `--no-fail-fast` to both the check and test runs. Nix tests and Nix-dependent test steps skip Windows, so a Windows-only Python behavior needs a platform-gated test or an in-seam fixture.

## Nix tests

Pure logic tests mirror `src/` literally under `tests/src/` and use `assert'` from `tests/lib.nix` and must be forced with `builtins.seq (builtins.deepSeq <tests> null)` or `builtins.all`. Lazy evaluation makes a counting-only test green with zero tests run: no test may rely on `success = true` with only `builtins.length`, and one-argument `builtins.deepSeq` is a partial application that forces nothing. `tests/src/nucleus/posix/posix-module-imports-tests.nix` compares `src/nucleus/posix/` against its aggregator, catching dropped modules that flake check and rebuild miss, and pins the module allowlist and age-key paths.

## Pytest suites

Pytest suites mirror `src/` literally under `tests/src/<area>/test_*.py` (`tests/src/nucleus/core/test_flags.py` mirrors `src/nucleus/core/flags.py`) and `scripts/` under `tests/scripts/` (`tests/scripts/test_apply.py` mirrors `scripts/apply.py`), and run on all three CI hosts with `uv run --locked pytest`. The `tests/` root holds only shared helpers, `tests/fixtures/` and allowlisted cross-repo meta-tests; `tests/test_test_layout.py` enforces the mirrors and root allowlist. The early gate lists each external-tool suite by explicit file path because it has not provisioned those tools: `--ignore=tests/src/...` and `--ignore=tests/scripts/...` entries and explicit root `--ignore=tests/test_<name>.py` files. The workflow names each file; no glob exists. `nucleus test` runs them after bootstrap; a new external-tool suite adds its explicit `tests/...` path there. Shared subprocess and tool helpers live in `tests/scripts_support.py`; missing tools fail the test.

## Users and fixtures

Never reference a real `src/users/<real-username>/`. Use `tests/fixtures/user-registry/` with `test-user` and its `repo_root`/`--repo-root`, or `src/users/default/` for baseline reads only; the fixture `default` symlinks to live `src/users/default`, so edits there are production edits. Temp users (`alice`, `bob`) cover temporary-checkout tests, and `nucleus.core.users` covers registry assembly including `primaryUser`. Constants live in `tests/fixtures/default.nix`. Never hardcode production usernames, copy production data into assertions, or create test users in production `src/users/`.

## Text-only checks

A text-only check needs all four conditions: no behavioral enforcement point exists, the match anchors to syntax, markers, or layout, failure names a defect, and nothing else enforces the rule. A text check failing on formatting is deleted.

## Validation

`uv run --locked pytest` (CI early gate excludes the external-tool suites); `uv run --locked pytest tests/src/nucleus/core/test_flags.py`; `uv run --locked pytest tests/test_test_layout.py`; `env -u VIRTUAL_ENV uv run --locked pytest` when a stale `VIRTUAL_ENV` is exported; `nix run ./src#nucleus -- check`; `nix run ./src#nucleus -- test --no-fail-fast`; `uv run --locked nucleus check --no-fail-fast`; `uv run --locked nucleus test --no-fail-fast`; `uv run --locked nucleus test --only-steps=nix-tests`; `uv run --locked nucleus check --only-steps=02 --scoped <edited.ps1>`; `uv run --locked nucleus test --only-steps=powershell-lint-test`; `nix-instantiate --eval --strict tests/src/<package>/<file>.nix`.

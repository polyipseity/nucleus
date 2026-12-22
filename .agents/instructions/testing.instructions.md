---
description: "Use when changes need test coverage, or authoring a check or test that reads source text."
name: "Testing Guidelines"
applyTo: "tests/**, src/nucleus_windows/host/**/*.yml, src/nucleus_windows/**/*.py, src/nucleus_check/**, src/nucleus_test/**, .github/workflows/**"
---

# Testing guidelines

Every feature or breaking change needs tests; layout mirrors `src/`. Nix tests and the system config evaluation need Nix, so Windows skips both, and the config evaluation also needs the materialized machine age key. `nucleus check` accumulates every failure and accepts `--fail-fast`; `nucleus test` fails fast by default and accepts `--no-fail-fast`; CI passes `--no-fail-fast` to both the check and test runs.

Nix tests must force evaluation with `builtins.seq (builtins.deepSeq <tests> null)` or `builtins.all`; counting-only tests are green with zero tests run. No test references a real production user; use `tests/fixtures/user-registry/` with `test-user`, `src/users/default/` only for baseline reads, or a selector's `repo_root` argument. `posix-module-imports-tests.nix` catches dropped modules from `src/nucleus/posix/`.

Pytest suites run through `uv run --locked pytest`, the `pytest` test step. `tests/scripts_support.py` holds the shared subprocess and tool helpers (`capture`, `require_tool`, `project_python`, `nucleus_command`); a missing tool fails the test rather than skipping, `pytest.mark.skipif` is for inherently host-specific behavior only with a stated reason, and subprocess assertions inspect exit status and output explicitly.

CI runs `uv run --locked pytest` on all three hosts. External-tool suites are listed explicitly in the early gate because they launch provisioned external tools, and the full `nucleus test` run runs them after provisioning. Nix tests and Nix-dependent test steps skip Windows. Windows-only Python behavior needs a platform-gated test under `tests/` or an in-seam fixture.

Assertions must discriminate and be confirmed by breaking the behavior. A text-only check needs all four: no behavioral point, structural match, actionable failure, no duplicate enforcement.

Validation: `uv run --locked pytest`; `env -u VIRTUAL_ENV uv run --locked pytest` when the shell exports a stale `VIRTUAL_ENV`; `uv run --locked nucleus test --only-steps=nix-tests`; `nix run ./src#nucleus -- check`; `nix run ./src#nucleus -- test --no-fail-fast`; `uv run --locked nucleus check --no-fail-fast`; `uv run --locked nucleus test --no-fail-fast`; `uv run --locked nucleus check --only-steps=02 --scoped <file.ps1>`; `uv run --locked nucleus test --only-steps=powershell-lint-test`; and `nix-instantiate --eval --strict tests/src/<package>/<file>.nix`. Details: `.agents/skills/nucleus-platform/references/testing.md`.

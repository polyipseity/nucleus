---
description: "Use when changes need test coverage, or authoring a check or test that reads source text."
name: "Testing Guidelines"
applyTo: "tests/**, src/hosts/Windows/**/*.yml, src/platforms/Windows/modules/**/*.ps1, src/scripts/tests/**, src/nucleus_check/**, src/nucleus_test/**, .github/workflows/**"
---

# Testing guidelines

Every feature or breaking change needs tests; layout mirrors `src/`. Nix tests and the system config evaluation need Nix, so Windows skips both, and the config evaluation also needs the materialized machine age key. `nucleus check` accumulates every failure and accepts `--fail-fast`; `nucleus test` fails fast by default and accepts `--no-fail-fast`, which CI passes to the test run only.

Nix tests must force evaluation with `builtins.seq (builtins.deepSeq <tests> null)` or `builtins.all`; counting-only tests are green with zero tests run. No test references a real production user; use `tests/fixtures/user-registry/` with `test-user`, `src/users/default/` only for baseline reads, or a selector's `repo_root` argument. `posix-module-imports-tests.nix` catches dropped modules from `src/modules/posix/`.

Assertions must discriminate and be confirmed by breaking the behavior. A text-only check needs all four: no behavioral point, structural match, actionable failure, no duplicate enforcement. A bash suite sources `src/scripts/tests/test-lib.sh` and ends with `finish_tests`, which emits `# nucleus-tally`; the runner fails a suite that sources the library without exactly one tally and exempts one that does not. A PowerShell suite is self-contained: a `*-tests.ps1` under `tests/scripts/`, the only `.ps1` spelling discovery matches. `exit` needs a subprocess, and `& script.ps1` does not set `$LASTEXITCODE`.

Windows coverage is narrower than POSIX: step 05 discovers only `*-tests.ps1`, so a bash suite has no Windows run, and a rule that must hold there belongs in a `.ps1` suite or a Python test under `tests/` (CI runs `uv run --locked pytest` on all three hosts).

Validation: `find tests/modules tests/integration tests/hosts -name '*.nix' -exec nix-instantiate --eval {} +`, `cd src && nix flake check`, `nix run ./src#check`, the PowerShell syntax and PSSA check steps, and `uv run --locked nucleus test --only-steps=nix-tests`. Details: `.agents/skills/nucleus-platform/references/testing.md`.

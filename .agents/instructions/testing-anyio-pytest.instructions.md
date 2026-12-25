---
description: "Use when creating or updating tests in tests/** or .agents/skills/**. Covers pytest, anyio async test patterns, deterministic assertions, and repository test command expectations."
name: "Testing with Pytest and AnyIO"
applyTo: "tests/**/*.py, .agents/skills/**/tests_*/*.py"
---

# Testing with Pytest and AnyIO

- Use `pytest` conventions and keep tests deterministic.
- Prefer `@pytest.mark.anyio` for async tests.
- Keep async backend expectations aligned with `tests/conftest.py` (`("asyncio", {"use_uvloop": True})`).
- Avoid network calls, external side effects, and flaky timing assumptions.
- Prefer explicit, descriptive assertions and failure messages.
- For static-policy checks (exports/docstrings), prefer AST parsing over importing modules with side effects.
- Keep tests in the configured paths:
    - `tests/src/`, mirroring `src/` literally (`tests/src/nucleus/core/test_flags.py` for `src/nucleus/core/flags.py`)
    - `tests/scripts/`, mirroring `scripts/` literally (`tests/scripts/test_apply.py` for `scripts/apply.py`)
    - `tests/` root only for shared helpers, `tests/fixtures/` and allowlisted cross-repo meta-tests (`tests/test_test_layout.py` enforces the mirrors and root allowlist)
    - `.agents/skills/**/tests_*`

The repository test is `nucleus test`, whose `pytest` step runs the full suite. Use `nucleus test --only-steps=pytest` to run that step alone, and `uv run --locked pytest <path>` for focused iteration.

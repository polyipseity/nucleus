"""Checks the shape of the pi extension surface without a type checker.

WHY shape, not types: type-aware checking needs pi's whole runtime dependency
closure. Mapping only its published declarations leaves 40 or more errors from
inside pi itself, and vendoring the closure costs more coupling than the
findings it would catch. The bun suites under
``tests/users/default/pi/extensions/`` are the gate for the behaviour these files
provide.
"""

import re

from tests.scripts_support import REPO_ROOT

"""Public API of this test module (empty)."""
__all__ = ()


def test_every_extension_file_exports_a_default_factory() -> None:
    """Each ``src/users/default/pi/extensions/*.ts`` file has an export default."""
    extension_dir = REPO_ROOT / "src/users/default/pi/extensions"
    files = sorted(
        path
        for path in extension_dir.iterdir()
        if path.is_file() and path.suffix == ".ts"
    )
    assert files, f"no .ts files under {extension_dir}"
    for path in files:
        assert re.search(r"export default ", path.read_text(encoding="utf-8")), (
            f"no 'export default' in {path}"
        )


def test_the_typescript_findings_baseline_is_gone() -> None:
    """The deleted findings baseline must not return."""
    baseline = REPO_ROOT / "tests/fixtures/typescript-findings.baseline"
    assert not baseline.exists(), (
        "tests/fixtures/typescript-findings.baseline still exists"
    )


def test_test_lib_does_not_require_deno() -> None:
    """The shell test library does not require deno."""
    test_lib = REPO_ROOT / "src/scripts/tests/test-lib.sh"
    text = test_lib.read_text(encoding="utf-8")
    assert "require_command deno" not in text, "require_command deno is still present"


def test_typing_conventions_records_the_dependency_closure_constraint() -> None:
    """The guidance states the real runtime-dependency constraint."""
    guidance = (
        REPO_ROOT
        / "src/users/default/agents/instructions/typing-conventions.instructions.md"
    )
    text = guidance.read_text(encoding="utf-8")
    assert "runtime dependency closure" in text, "the baseline paragraph is still there"

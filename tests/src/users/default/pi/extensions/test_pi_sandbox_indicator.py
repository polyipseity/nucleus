"""The Pi sandbox indicator and context extension suites run under bun."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test files for the Pi sandbox extension suites."""
_SUITES = (
    REPO_ROOT / "tests/src/users/default/pi/extensions/sandbox-indicator-tests.ts",
    REPO_ROOT / "tests/src/users/default/pi/extensions/sandbox-context-tests.ts",
)


def test_pi_sandbox_extension_tests_pass_under_bun() -> None:
    """Both suites exit zero and report a non-zero passing test count."""
    bun_test_suites(*_SUITES)

"""The Pi status-style helper suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the Pi status-style helper."""
_SUITE = (
    REPO_ROOT / "tests/src/users/default/pi/extensions/shared/status-style-tests.ts"
)


def test_status_style_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

"""The Pi Command Code session-header suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the Pi Command Code session-header suite."""
_SUITE = (
    REPO_ROOT / "tests/src/users/default/pi/extensions/commandcode-session-tests.ts"
)


def test_pi_commandcode_session_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

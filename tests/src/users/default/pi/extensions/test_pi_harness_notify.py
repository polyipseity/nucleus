"""The Pi harness-notify extension suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the Pi harness-notify extension."""
_SUITE = REPO_ROOT / "tests/src/users/default/pi/extensions/harness-notify-tests.ts"


def test_pi_harness_notify_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

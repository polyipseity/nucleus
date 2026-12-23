"""The OpenCode plugin import suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the OpenCode plugin imports."""
_SUITE = REPO_ROOT / "tests/src/users/default/opencode/plugins/plugin-import-tests.ts"


def test_opencode_plugin_import_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

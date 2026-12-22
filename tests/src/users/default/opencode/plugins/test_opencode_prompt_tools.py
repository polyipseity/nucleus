"""The OpenCode prompt-tools plugin suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the OpenCode prompt-tools plugin."""
_SUITE = (
    REPO_ROOT
    / "tests/src/users/default/opencode/plugins/prompt-tools/prompt-tools.test.ts"
)


def test_opencode_prompt_tools_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

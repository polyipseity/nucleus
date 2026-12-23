"""The Claude prompt-tools hook suite runs under bun with real passing cases."""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()

"""The bun test file for the Claude prompt-tools hook."""
_SUITE = (
    REPO_ROOT
    / "tests/src/users/default/claude/plugins/nucleus-prompt-tools/hooks/prompt-tools.test.ts"
)


def test_claude_prompt_tools_tests_pass_under_bun() -> None:
    """The suite exits zero and reports a non-zero passing test count."""
    bun_test_suites(_SUITE)

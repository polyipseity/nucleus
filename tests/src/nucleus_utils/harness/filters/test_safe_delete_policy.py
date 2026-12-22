"""The deletion policy suite runs under bun with real passing cases.

The wrapper enforces the two failure modes a bare ``bun test`` call would hide
in a log: a non-zero exit and a vacuous zero-pass run.
"""

from tests.scripts_support import REPO_ROOT, bun_test_suites

"""Public API of this test module (empty)."""
__all__ = ()


def test_deletion_policy_suite_passes_under_bun() -> None:
    """The TypeScript policy suite exits zero and reports a non-zero pass count."""
    suite = (
        REPO_ROOT
        / "tests/src/nucleus_utils/harness/filters/safe-delete-policy-tests.ts"
    )
    bun_test_suites(suite)

"""The deletion policy suite runs under bun and reports real passing cases.

The wrapper enforces the two failure modes a bare ``bun test`` call would hide
in a log: a non-zero exit and a vacuous zero-pass run.
"""

import re

from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()


def test_deletion_policy_suite_passes_under_bun() -> None:
    """The TypeScript policy suite exits zero and reports a non-zero pass count."""
    bun = require_tool("bun")
    suite = (REPO_ROOT / "tests/scripts/notify/safe-delete-policy-tests.ts").resolve()
    completed = capture((bun, "test", str(suite)), cwd=REPO_ROOT)
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, " ".join(output.splitlines()[-20:])
    assert re.search(r"(^|[^0-9])[1-9][0-9]* pass", output, re.MULTILINE), (
        "no non-zero pass count in: " + " ".join(output.splitlines()[-5:])
    )

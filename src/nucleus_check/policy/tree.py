"""Which paths a repository-policy pattern scan may read.

Vendored code, secrets, and the violation fixtures are other concerns' files, and
the policy step files carry the pattern text itself, so a scan skips all of them.
The walk itself is :mod:`nucleus.core.tree`.
"""

from re import Pattern

"""Public API of this module."""
__all__ = ("POLICY_STEP_LEAVES", "SCAN_EXCLUDED_PREFIXES", "scan_target")

"""Prefixes no pattern scan may read: vendored code, secrets, and violation fixtures."""
SCAN_EXCLUDED_PREFIXES = ("vendor/", "src/secrets/", "tests/fixtures/")

"""The policy step files that carry a scan's own pattern text.

ref: allow-and-deny-lists.instructions.md#C5 -- self-references are dynamic
"""
POLICY_STEP_LEAVES = frozenset(
    {
        "11-repo-policy-grep.ps1",
        "12-repo-policy-pattern.ps1",
        "13-repo-policy-data.ps1",
    }
)


def scan_target(path: str, extension: Pattern[str]) -> bool:
    """Return whether a pattern scan may read ``path`` for a rule with ``extension``."""
    if path.startswith(SCAN_EXCLUDED_PREFIXES):
        return False
    if _basename(path) in POLICY_STEP_LEAVES:
        return False
    return extension.search(path) is not None


def _basename(path: str) -> str:
    """Return the last component of ``path``, whichever separator it uses."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]

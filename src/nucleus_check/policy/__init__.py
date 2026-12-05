"""The pattern-policy engine the repository-policy steps share.

Steps 12 and 13 are the two bodies ported onto it. Their rules read code
annotations, match patterns line by line, and print a report grouped by rule.
Step 11 keeps its own rules and joins later, so the pieces it will need live
here: :mod:`findings` for a located message and the per-rule tally,
:mod:`suppress` for a ``# check-suppress:<id>`` annotation, and :mod:`tree` for
the file lists a rule scans.
"""

from nucleus.core.tree import Tree, TreeError
from nucleus_check.policy.findings import (
    Finding,
    Report,
    RuleReport,
    Totals,
    collect,
)
from nucleus_check.policy.suppress import Annotation, Suppressions
from nucleus_check.policy.tree import scan_target

"""Public API of this package."""
__all__ = (
    "Annotation",
    "Finding",
    "Report",
    "RuleReport",
    "Suppressions",
    "Totals",
    "Tree",
    "TreeError",
    "collect",
    "scan_target",
)

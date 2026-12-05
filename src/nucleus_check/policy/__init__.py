"""The pattern-policy engine the repository-policy steps share.

Step 12 is the first body ported onto it and the only one this slice moves. Its
thirteen rules read code annotations, match patterns line by line, and print a
report grouped by rule. Steps 11 and 13 keep their own rules and join later, so
the pieces they need already live here: :mod:`findings` for a located message
and the per-rule tally, :mod:`suppress` for a ``# check-suppress:<id>``
annotation, and :mod:`tree` for the file lists a rule scans.
"""

from nucleus_check.policy.findings import (
    Finding,
    Report,
    RuleReport,
    Totals,
    collect,
)
from nucleus_check.policy.suppress import Annotation, Suppressions
from nucleus_check.policy.tree import Tree, TreeError, scan_target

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

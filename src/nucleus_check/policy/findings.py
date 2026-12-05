"""A located policy violation, its per-rule tally, and the suppression pass.

A rule reports :class:`Finding` records, and :func:`collect` turns them into one
:class:`RuleReport`. Collection is where suppression is applied, which is what
separates the two cases a rule's count has to keep apart: a rule that matched
nothing reports nothing, and a rule whose every match is accepted by an
annotation reports nothing too but still counts as matched. A :class:`Report`
then holds the rule reports in the order they were collected, so the printed
order is the declaration order rather than the order matches happened to be
found.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from nucleus_check.policy.suppress import Suppressions

"""Public API of this module."""
__all__ = ("Finding", "Report", "RuleReport", "Totals", "collect")


@dataclass(frozen=True, slots=True)
class Finding:
    """One policy violation: the rule that found it and the message it prints.

    ``path`` is repository-relative and ``line`` is one-based. ``line`` of
    ``None`` marks a finding about the file as a whole, such as a forbidden file
    name, which is what makes a file-level annotation apply to it.
    """

    rule: str
    path: str
    message: str
    line: int | None = None

    @property
    def reference(self) -> str:
        """Return the ``path:line`` a reader jumps to, or ``path`` for a whole file."""
        if self.line is None:
            return self.path
        return f"{self.path}:{self.line}"


@dataclass(frozen=True, slots=True)
class Totals:
    """How many findings one rule produced and how many of them it printed."""

    matched: int
    reported: int

    @property
    def suppressed(self) -> int:
        """Return the matches an annotation accepted and the report left out."""
        return self.matched - self.reported


@dataclass(frozen=True, slots=True)
class RuleReport:
    """One rule's printed findings, with the count it matched before suppression."""

    rule: str
    findings: tuple[Finding, ...]
    matched: int

    @property
    def totals(self) -> Totals:
        """Return the matched and reported counts this rule contributes."""
        return Totals(matched=self.matched, reported=len(self.findings))

    @property
    def passed(self) -> bool:
        """Return whether the rule reported nothing."""
        return not self.findings


@dataclass(frozen=True, slots=True)
class Report:
    """Every rule's report, in the order the rules were collected."""

    rules: tuple[RuleReport, ...]

    def of(self, rule: str) -> RuleReport:
        """Return the report collected for ``rule``, or raise ``KeyError``.

        A rule that never ran is a caller mistake: an empty report would read as
        a pass, which is the one answer a missing rule must not produce.
        """
        for collected in self.rules:
            if collected.rule == rule:
                return collected
        raise KeyError(rule)

    def findings(self) -> tuple[Finding, ...]:
        """Return every printed finding, grouped by rule in collection order."""
        return tuple(
            finding for collected in self.rules for finding in collected.findings
        )


def collect(
    rule: str,
    findings: Iterable[Finding],
    *,
    suppressions: Suppressions | None = None,
    window: int = 0,
) -> RuleReport:
    """Return ``rule``'s report, dropping the findings an annotation accepts.

    ``suppressions`` holds the annotations read for this rule, and ``window`` is
    how many lines above a finding that annotation may sit; the rule owns that
    distance because it is the rule's own reading of the annotation contract.
    Every finding counts as matched whether or not it prints, so a rule whose
    matches were all accepted still differs from one that matched nothing.
    """
    matched = 0
    reported: list[Finding] = []
    for finding in findings:
        matched += 1
        if suppressions is not None and suppressions.covers(
            finding.path, finding.line, window=window
        ):
            continue
        reported.append(finding)
    return RuleReport(rule=rule, findings=tuple(reported), matched=matched)

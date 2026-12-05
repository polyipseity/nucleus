"""Reading ``# check-suppress:<id>`` annotations and the scope each one covers.

The annotation grammar and its categories are in
``.agents/skills/nucleus-citation/references/comment-annotations.md``. What this
module adds is the reading the rules share: an annotation attaches to the line
it sits on, never to a later line, and a finding about a file as a whole is
accepted by an annotation anywhere in that file. A rule that also looks upward,
such as the config-method rule's ten-line window, passes its own distance into
:meth:`Suppressions.covers` instead of the reader guessing it.

Reading matches the shell scans: a line carries the annotation when it contains
the literal ``# check-suppress:<id>``, case-insensitively, which is what
``grep -HnFi`` matched.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from nucleus_check.policy.tree import Tree

"""Public API of this module."""
__all__ = ("Annotation", "Suppressions")


@dataclass(frozen=True, slots=True)
class Annotation:
    """One annotation line: the file it sits in and the one-based line number."""

    path: str
    line: int


@dataclass(frozen=True, slots=True)
class Suppressions:
    """Every annotation read for one rule, as the lines it sits on."""

    rule: str
    entries: frozenset[Annotation]

    @classmethod
    def read(cls, rule: str, paths: Iterable[str], *, tree: Tree) -> Suppressions:
        """Return the annotations for ``rule`` found in ``paths``.

        An unreadable file is a hard error: a scan that skipped it would report a
        violation as unaccepted when the accepting annotation merely could not be
        read.
        """
        needle = f"# check-suppress:{rule}".lower()
        entries: set[Annotation] = set()
        for path in paths:
            for number, line in enumerate(tree.lines(path), start=1):
                if needle in line.lower():
                    entries.add(Annotation(path=path, line=number))
        return cls(rule=rule, entries=frozenset(entries))

    def covers(self, path: str, line: int | None, *, window: int = 0) -> bool:
        """Return whether an annotation accepts the finding at ``path`` and ``line``.

        A ``line`` of ``None`` is a finding about the whole file, so any
        annotation in that file accepts it. Otherwise the annotation must sit on
        the finding's own line, or within ``window`` lines above it; the window
        never reaches below line one.
        """
        if line is None:
            return any(entry.path == path for entry in self.entries)
        lowest = max(1, line - window)
        return any(
            Annotation(path=path, line=number) in self.entries
            for number in range(lowest, line + 1)
        )

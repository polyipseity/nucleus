"""The F1 lines and F4 summary table a step command writes.

The F1 format lives in :mod:`nucleus.core.output`; this module binds it to a
command's default label and writes the summary. Every F1 line carries a source
label: the command itself when no step is involved, or the step's label for a
step's own messages. A step label is built once by :func:`label`, and
prepare probes use :func:`prepare_label`.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TextIO

from nucleus.core.identity import Identity
from nucleus.core.output import (
    Level,
    Palette,
    Style,
    emit,
    palette,
)
from nucleus.core.steps.registry import Outcome, Status, Step
from nucleus.core.stream import forward_text

"""Public API of this module."""
__all__ = ("Reporter", "label", "prepare_label", "step_label")


def label(command: str, number: int, identity: Identity) -> str:
    """Return the F1 label a step's lines carry: ``command[NN display name]``."""
    return _format_label(command, number, identity.name)


def step_label[ContextT](command: str, number: int, step: Step[ContextT]) -> str:
    """Return the F1 label a step's own lines carry, from its display name."""
    return _format_label(command, number, step.name)


def _format_label(command: str, number: int, name: str) -> str:
    """Return one step label: the command, the two-digit number, and the name."""
    return f"{command}[{number:02d} {name}]"


def prepare_label(command: str) -> str:
    """Return the F1 label a prepare probe's lines carry: ``command[prepare]``."""
    return f"{command}[prepare]"


@dataclass(frozen=True, slots=True)
class Reporter:
    """One command's F1 to F4 writers.

    ``command`` is the label a line carries when the caller names no source.
    Step writers pass the step's own label explicitly, so one command writes
    command-level lines and step-labelled lines through the same renderer.
    """

    command: str

    def message(
        self,
        message: str,
        *,
        label: str | None = None,
        paint: Palette | None = None,
    ) -> None:
        """Write one unlevelled F1 line, which is ``say``."""
        self._line(label, message, None, paint)

    def error(
        self,
        message: str,
        *,
        label: str | None = None,
        paint: Palette | None = None,
    ) -> None:
        """Write one F1 error line to stderr, which is ``error``."""
        self._line(label, message, Level.ERROR, paint)

    def warning(
        self,
        message: str,
        *,
        label: str | None = None,
        paint: Palette | None = None,
    ) -> None:
        """Write one F1 warning line to stderr, which is ``warn``."""
        self._line(label, message, Level.WARNING, paint)

    def notice(
        self,
        message: str,
        *,
        label: str | None = None,
        paint: Palette | None = None,
    ) -> None:
        """Write one F1 notice line to stdout, which is ``notice``."""
        self._line(label, message, Level.NOTICE, paint)

    def blank(self) -> None:
        """Write the one empty line a fail-fast report puts around its row."""
        _write(sys.stdout, "\n")

    def row[ContextT](self, outcome: Outcome[ContextT], paint: Palette) -> None:
        """Write one F4 table row on its own."""
        _write(sys.stdout, self.row_text(outcome, paint) + "\n")

    def row_text[ContextT](self, outcome: Outcome[ContextT], paint: Palette) -> str:
        """Return one table row: the dim number, the glyph, the duration, the name."""
        step = outcome.step
        number = paint.paint(Style.DIM, f"step {step.number:2d}")
        if outcome.status is Status.PASS:
            glyph = paint.paint(Style.GREEN, "✓")
        elif outcome.status is Status.FAIL:
            glyph = paint.paint(Style.RED, "✗")
        else:
            glyph = paint.paint(Style.YELLOW, "–")
        duration = "–" if outcome.status is Status.SKIP else _duration(outcome.seconds)
        timed = paint.paint(Style.DIM, f"{duration:>8}")
        return f"  {number}  {glyph}  {timed}  {step.name}"

    def failure[ContextT](
        self, steps: Sequence[Step[ContextT]], *, paint: Palette
    ) -> None:
        """Write the closing failure pair: the F1 error line and the failed list."""
        listed = ", ".join(f"{step.number:02d} {step.name}" for step in steps)
        self.error(f"some checks failed: steps {listed}", paint=paint)
        _write(sys.stdout, f"  Failed steps: {listed}\n")

    def summary[ContextT](
        self,
        outcomes: Sequence[Outcome[ContextT]],
        *,
        paint: Palette,
        wall_seconds: float,
        quiet: bool = False,
    ) -> None:
        """Write the F4 table, the two totals, and the run's closing verdict.

        ``quiet`` suppresses only the passing verdict line; the table, totals,
        and failure lines always print.
        """
        ordered = sorted(outcomes, key=lambda outcome: outcome.step.number)
        _write(sys.stdout, "\n")
        for outcome in ordered:
            _write(sys.stdout, self.row_text(outcome, paint) + "\n")
        _write(sys.stdout, "\n")
        total = sum(
            outcome.seconds for outcome in ordered if outcome.status is not Status.SKIP
        )
        for label, seconds in (
            ("  sum of steps:", total),
            ("  wall clock:  ", wall_seconds),
        ):
            _write(
                sys.stdout, f"{paint.paint(Style.DIM, label)} {_duration(seconds):>8}\n"
            )
        _write(sys.stdout, "\n")
        failed = [outcome.step for outcome in ordered if outcome.status is Status.FAIL]
        if failed:
            self.failure(failed, paint=paint)
            return
        if not quiet:
            self.message("all checks passed.", paint=paint)

    def _line(
        self,
        label: str | None,
        message: str,
        level: Level | None,
        paint: Palette | None,
    ) -> None:
        """Write one F1 line at ``level`` under ``label`` or the command label."""
        emit(
            self.command if label is None else label,
            message,
            level=level,
            palette=paint if paint is not None else palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )


def _write(stream: TextIO, text: str) -> None:
    """Write one reporter line through the console's one encoding policy.

    Every row carries a check mark or a cross, and a Windows console encodes as
    cp1252, which has neither: the raw write raised and ended a run that had
    already done its work. :func:`forward_text` replaces what the console cannot
    carry and flushes, so a step's two streams keep their order.
    """
    forward_text(stream, text)


def _duration(seconds: float) -> str:
    """Return a duration in the runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"

"""The F3 step header and the F4 summary table ``nucleus check`` writes.

Both formats are the ones in ``src/scripts/lib/step-runner.sh`` and
``src/scripts/lib/lib.sh``: a bold cyan section line before each step, then a
dim two-space-indented table whose verdict glyph is green, red, or yellow, and
whose duration is right-aligned to eight columns.
"""

import sys
from collections.abc import Sequence

from nucleus.core.output import Level, Palette, Style, emit, format_section
from nucleus_check.steps import Outcome, Status, Step

"""Public API of this module."""
__all__ = ("print_header", "print_summary")

"""The label every line this command writes carries."""
_COMMAND = "check"


def print_header(step: Step, paint: Palette) -> None:
    """Write the F3 header that opens one step, preceded by a blank line."""
    title = f"[{step.number:02d}] {step.name}"
    sys.stdout.write("\n" + format_section(title, paint=paint) + "\n")


def print_summary(
    outcomes: Sequence[Outcome], *, paint: Palette, wall_seconds: float
) -> None:
    """Write the F4 table, the two totals, and the run's closing verdict."""
    ordered = sorted(outcomes, key=lambda outcome: outcome.step.number)
    sys.stdout.write("\n")
    for outcome in ordered:
        sys.stdout.write(_row(outcome, paint) + "\n")
    sys.stdout.write("\n")
    total = sum(
        outcome.seconds for outcome in ordered if outcome.status is not Status.SKIP
    )
    for label, seconds in (
        ("  sum of steps:", total),
        ("  wall clock:  ", wall_seconds),
    ):
        sys.stdout.write(f"{paint.paint(Style.DIM, label)} {_duration(seconds):>8}\n")
    sys.stdout.write("\n")
    failed = [
        str(outcome.step.number) for outcome in ordered if outcome.status is Status.FAIL
    ]
    if failed:
        numbers = " ".join(failed)
        emit(
            _COMMAND,
            f"some checks failed: steps {numbers}",
            level=Level.ERROR,
            palette=paint,
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        sys.stdout.write(f"  Failed steps: {numbers}\n")
        return
    emit(
        _COMMAND,
        "all checks passed.",
        palette=paint,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _row(outcome: Outcome, paint: Palette) -> str:
    """Return one table row: the dim number, the glyph, the duration, and the name."""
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


def _duration(seconds: float) -> str:
    """Return a duration in the shell runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"

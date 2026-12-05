"""The F2 and F3 lines and the F4 summary table ``nucleus check`` writes.

F3 is the section header before each step, F4 the dim two-space-indented table
with its green, red, or yellow verdict glyph and eight-column duration, and F2
the dim ``[step NN]`` marker that prefixes every line a step writes. All three
formats are the ones in ``src/scripts/lib/step-runner.sh`` and
``src/scripts/lib/lib.sh``.
"""

import sys
from collections.abc import Sequence
from typing import TextIO

from nucleus.core.output import (
    Level,
    Palette,
    Style,
    emit,
    format_message,
    format_section,
    format_step_marker,
    palette,
)
from nucleus.core.process import Completed
from nucleus_check.registration import StepContext
from nucleus_check.steps import Outcome, Status, Step

"""Public API of this module."""
__all__ = (
    "print_header",
    "print_step_error",
    "print_step_message",
    "print_step_notice",
    "print_step_output",
    "print_step_warning",
    "print_summary",
)

"""The label every line this command writes carries."""
_COMMAND = "check"


def _write(stream: TextIO, text: str) -> None:
    """Write ``text`` and flush it, so a step's two streams keep their order."""
    stream.write(text)
    stream.flush()


def print_header(step: Step, paint: Palette, *, state: str | None = None) -> None:
    """Write the F3 header that opens one step, preceded by a blank line.

    ``state`` is the runner's reason for not starting the step, which
    ``step-runner.sh`` appended to the header
    (``=== [10] Completions === not applicable (mode: full)``) instead of
    leaving the step's dash row unexplained.
    """
    title = f"[{step.number:02d}] {step.name}"
    suffix = "" if state is None else f" {state}"
    _write(sys.stdout, "\n" + format_section(title, paint=paint) + suffix + "\n")


def print_step_message(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line: the dim marker, then the message the step reports.

    The body is an unlevelled F1 line, so the step reads ``[step 01] check:
    treefmt OK.``, the line the shell runner produced by prefixing the step's
    captured output with its marker.
    """
    active = paint if paint is not None else palette()
    line = format_message(_COMMAND, message, paint=active)
    _write(sys.stdout, format_step_marker(context.number, line, paint=active) + "\n")


def print_step_error(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 error, on stderr where errors belong."""
    active = paint if paint is not None else palette()
    line = format_message(_COMMAND, message, level=Level.ERROR, paint=active)
    _write(sys.stderr, format_step_marker(context.number, line, paint=active) + "\n")


def print_step_notice(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 notice, on stdout where notices belong."""
    active = paint if paint is not None else palette()
    line = format_message(_COMMAND, message, level=Level.NOTICE, paint=active)
    _write(sys.stdout, format_step_marker(context.number, line, paint=active) + "\n")


def print_step_warning(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 warning, on stderr where warnings belong."""
    active = paint if paint is not None else palette()
    line = format_message(_COMMAND, message, level=Level.WARNING, paint=active)
    _write(sys.stderr, format_step_marker(context.number, line, paint=active) + "\n")


def print_step_output(
    context: StepContext, completed: Completed, *, paint: Palette | None = None
) -> None:
    """Write a finished child's two streams as F2 lines, each on its own stream.

    The child's text is passed through unchanged, so a tool's own findings read
    as it wrote them and only the marker is added.
    """
    active = paint if paint is not None else palette()
    for stream, text in (
        (sys.stdout, completed.stdout),
        (sys.stderr, completed.stderr),
    ):
        for line in text.splitlines():
            marker = format_step_marker(context.number, line, paint=active)
            _write(stream, marker + "\n")


def print_summary(
    outcomes: Sequence[Outcome], *, paint: Palette, wall_seconds: float
) -> None:
    """Write the F4 table, the two totals, and the run's closing verdict."""
    ordered = sorted(outcomes, key=lambda outcome: outcome.step.number)
    _write(sys.stdout, "\n")
    for outcome in ordered:
        _write(sys.stdout, _row(outcome, paint) + "\n")
    _write(sys.stdout, "\n")
    total = sum(
        outcome.seconds for outcome in ordered if outcome.status is not Status.SKIP
    )
    for label, seconds in (
        ("  sum of steps:", total),
        ("  wall clock:  ", wall_seconds),
    ):
        _write(sys.stdout, f"{paint.paint(Style.DIM, label)} {_duration(seconds):>8}\n")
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

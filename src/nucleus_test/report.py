"""The F1, F2, F3, and F4 lines ``nucleus test`` writes.

The formats are the ones in ``src/scripts/lib/lib.sh`` and
``src/scripts/lib/step-runner.sh``, and the shapes match
:mod:`nucleus_check.report` because the two commands share one runner design.
The module is separate rather than shared because every F1 line carries the
command that wrote it: ``check`` writes ``check:`` and this command writes
``test:``, and a shared renderer keyed on a mutable module global would be the
one thing an immutable-by-default runner cannot have.

A step's body writes through the ``step_*`` helpers, which the runner redirects
into the step's capture, so the body never decides what reaches the console.
"""

import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TextIO

from nucleus.core.output import (
    Level,
    Palette,
    Style,
    emit,
    format_message,
    format_section,
    palette,
)
from nucleus_test.registration import Registered, RunContext
from nucleus_test.steps import Outcome, Status

"""Public API of this module."""
__all__ = (
    "Capture",
    "print_blank",
    "print_capture",
    "print_failure",
    "print_header",
    "print_message",
    "print_raw",
    "print_row",
    "print_step_error",
    "print_step_message",
    "print_step_notice",
    "print_step_warning",
    "print_summary",
)

"""The label every line this command writes carries."""
_COMMAND = "test"

"""The no-scope convention's marker in a step's captured output.

``step-runner.sh`` matched ``(^|: )0 .+ in scope``: a step that emits through
``say`` prefixes its label, so a real line reads ``test: 0 Nix files in scope``
and never starts with ``0``.
"""
_NO_SCOPE = re.compile(r"(^|: )0 .+ in scope")


@dataclass(frozen=True, slots=True)
class Capture:
    """One step's captured streams: the header it opened with and its own lines."""

    header: str
    lines: tuple[str, ...]


def _write(stream: TextIO, text: str) -> None:
    """Write ``text`` and flush it, so a step's two streams keep their order."""
    stream.write(text)
    stream.flush()


def print_blank() -> None:
    """Write the one empty line the runner puts around a report block."""
    _write(sys.stdout, "\n")


def print_message(message: str, *, paint: Palette | None = None) -> None:
    """Write one unlevelled F1 line, which is ``say``: ``test: <message>``."""
    _write(sys.stdout, format_message(_COMMAND, message, paint=paint) + "\n")


def print_raw(text: str, *, stream: TextIO | None = None) -> None:
    """Write a child's own text unchanged, as the shell let a tool write it.

    The shell step ran the tool with its streams attached to the step's FIFO, so
    a tool's findings reached the capture without a label or a rewritten line.
    ``stream`` keeps a line on the stream the shell wrote it to, which matters
    for a tool whose own output stays on stdout while the step's progress lines
    go to stderr.
    """
    _write(sys.stdout if stream is None else stream, text)


def print_error(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 error line to stderr, which is ``error``."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_warning(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 warning line to stderr, which is ``warn``."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.WARNING,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_notice(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 notice line to stdout, which is ``notice``."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.NOTICE,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_step_message(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one unlevelled F1 line for a step body, labelled ``test:``."""
    active = paint if paint is not None else palette()
    _write(sys.stdout, format_message(_COMMAND, message, paint=active) + "\n")


def print_step_error(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 error line for a step body."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.ERROR,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_step_warning(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 warning line for a step body."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.WARNING,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_step_notice(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 notice line for a step body."""
    active = paint if paint is not None else palette()
    emit(
        _COMMAND,
        message,
        level=Level.NOTICE,
        palette=active,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def print_header(step: Registered, paint: Palette, *, state: str | None = None) -> None:
    """Write the F3 header that opens one step, preceded by a blank line.

    ``state`` is the runner's reason for not starting the step, which
    ``step-runner.sh`` appended to the header instead of leaving the step's
    dash row unexplained.
    """
    title = f"[{step.number:02d}] {step.name}"
    suffix = "" if state is None else f" {state}"
    _write(sys.stdout, "\n" + format_section(title, paint=paint) + suffix + "\n")


def print_capture(
    capture: Capture,
    *,
    paint: Palette,
    marker: int | None = None,
    stream: TextIO | None = None,
) -> None:
    """Write one step's captured output, highlighting its header line.

    ``step-runner.sh`` wrote the header into the step's capture and recoloured
    every ``=== `` line while replaying, so a replay reads the same bytes as a
    live section. ``marker`` prefixes each line with the step's F2 marker, which
    is what ``--verbose`` streams; ``stream`` chooses where the replayed lines
    go, stderr for a live stream and stdout for the summary.
    """
    target = sys.stdout if stream is None else stream
    prefix = "" if marker is None else format_marker(marker, paint) + " "
    for line in (capture.header, *capture.lines):
        painted = _section(line, paint) if line.startswith("=== ") else line
        _write(target, prefix + painted + "\n")


def format_marker(number: int, paint: Palette) -> str:
    """Return the dim ``[step NN]`` marker a streamed line carries."""
    return paint.paint(Style.DIM, f"[step {number:02d}]")


def print_row(outcome: Outcome, paint: Palette) -> None:
    """Write one F4 table row on its own."""
    _write(sys.stdout, _row(outcome, paint) + "\n")


def print_failure(numbers: Sequence[int], *, paint: Palette) -> None:
    """Write the closing failure pair: the F1 error line and the failed-step list."""
    listed = " ".join(str(number) for number in numbers)
    print_error(f"some checks failed: steps {listed}", paint=paint)
    _write(sys.stdout, f"  Failed steps: {listed}\n")


def print_summary(
    outcomes: Sequence[Outcome],
    *,
    paint: Palette,
    wall_seconds: float,
    captures: Mapping[int, Capture] | None = None,
    verbose_ids: Sequence[str] = (),
) -> None:
    """Write the F4 table, replaying the captures the rules call for, then the verdict.

    A step's output is replayed when the caller asked to stream its id, when it
    failed, and when it passed having found nothing in scope, which is
    ``aggregate_results``' own three rules.
    """
    ordered = sorted(outcomes, key=lambda outcome: outcome.step.number)
    _write(sys.stdout, "\n")
    for outcome in ordered:
        _write(sys.stdout, _row(outcome, paint) + "\n")
        if captures is None:
            continue
        capture = captures.get(outcome.step.number)
        if capture is None or not _replay(outcome, capture, verbose_ids):
            continue
        print_capture(capture, paint=paint)
    _write(sys.stdout, "\n")
    total = sum(
        outcome.seconds for outcome in ordered if outcome.status is not Status.SKIP
    )
    for label, seconds in (
        ("  sum of steps:", total),
        ("  wall clock:  ", wall_seconds),
    ):
        _write(sys.stdout, f"{paint.paint(Style.DIM, label)} {_duration(seconds):>8}\n")
    _write(sys.stdout, "\n")
    failed = [
        outcome.step.number for outcome in ordered if outcome.status is Status.FAIL
    ]
    if failed:
        print_failure(failed, paint=paint)
        return
    print_message("all checks passed.", paint=paint)


def _replay(outcome: Outcome, capture: Capture, verbose_ids: Sequence[str]) -> bool:
    """Return whether this step's capture belongs in the summary."""
    if outcome.status is Status.FAIL:
        return True
    if "*" in verbose_ids or outcome.step.step_id in verbose_ids:
        return True
    return any(_NO_SCOPE.search(line) for line in capture.lines)


def _section(line: str, paint: Palette) -> str:
    """Return a captured header line recoloured as the F3 section it spells."""
    title = line.removeprefix("=== ")
    if title.endswith(" ==="):
        title = title.removesuffix(" ===")
    return format_section(title, paint=paint)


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

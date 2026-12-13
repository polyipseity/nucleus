"""The F1, F2, F3, and F4 lines a step command writes.

The F1 formats are the ones in :mod:`nucleus.core.output`; the F2, F3, and F4
lines are this module's. Every F1 line carries the command that wrote it, so the
reporter takes the command name as a field rather than reading a module global: ``check`` writes ``check:`` and ``test`` writes ``test:`` from the
same renderer. A step's lines either carry the ``[step NN]`` marker as they are
written (``check``) or are captured and marked when replayed (``test``), which is
the ``marker`` flag.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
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
from nucleus.core.steps.registry import Outcome, Status, Step
from nucleus.core.stream import forward_text

"""Public API of this module."""
__all__ = ("Capture", "Reporter", "section_title")


"""The levels whose line belongs on stderr; every other line goes to stdout."""
_STDERR_LEVELS = frozenset({Level.ERROR, Level.WARNING})


@dataclass(frozen=True, slots=True)
class Capture:
    """One step's captured streams: the header it opened with and its own lines."""

    header: str
    lines: tuple[str, ...]


def section_title[ContextT](step: Step[ContextT]) -> str:
    """Return the F3 title ``=== [NN] Name ===`` a step's header spells."""
    return f"=== [{step.number:02d}] {step.name} ==="


@dataclass(frozen=True, slots=True)
class Reporter:
    """One command's F1 to F4 writers.

    ``command`` is the F1 label every line carries. ``marker`` says whether a
    step's own lines carry the dim ``[step NN]`` prefix where they are written;
    a command that captures a body's output and replays it under the marker
    leaves the capture unmarked and passes ``marker`` to :meth:`capture`.
    """

    command: str
    marker: bool = True

    def header[ContextT](
        self, step: Step[ContextT], paint: Palette, *, state: str | None = None
    ) -> None:
        """Write the F3 header that opens one step, preceded by a blank line.

        ``state`` is the runner's reason for not starting the step, which
        the runner appended to the header instead of leaving the step's
        dash row unexplained.
        """
        title = f"[{step.number:02d}] {step.name}"
        suffix = "" if state is None else f" {state}"
        _write(sys.stdout, "\n" + format_section(title, paint=paint) + suffix + "\n")

    def message(self, message: str, *, paint: Palette | None = None) -> None:
        """Write one unlevelled F1 line, which is ``say``."""
        active = paint if paint is not None else palette()
        _write(sys.stdout, format_message(self.command, message, paint=active) + "\n")

    def error(self, message: str, *, paint: Palette | None = None) -> None:
        """Write one F1 error line to stderr, which is ``error``."""
        self._level(message, Level.ERROR, paint)

    def warning(self, message: str, *, paint: Palette | None = None) -> None:
        """Write one F1 warning line to stderr, which is ``warn``."""
        self._level(message, Level.WARNING, paint)

    def notice(self, message: str, *, paint: Palette | None = None) -> None:
        """Write one F1 notice line to stdout, which is ``notice``."""
        self._level(message, Level.NOTICE, paint)

    def step_message(
        self, number: int, message: str, *, paint: Palette | None = None
    ) -> None:
        """Write one unlevelled F1 line for a step body."""
        self._step_line(number, message, None, paint)

    def step_error(
        self, number: int, message: str, *, paint: Palette | None = None
    ) -> None:
        """Write one F1 error line for a step body."""
        self._step_line(number, message, Level.ERROR, paint)

    def step_warning(
        self, number: int, message: str, *, paint: Palette | None = None
    ) -> None:
        """Write one F1 warning line for a step body."""
        self._step_line(number, message, Level.WARNING, paint)

    def step_notice(
        self, number: int, message: str, *, paint: Palette | None = None
    ) -> None:
        """Write one F1 notice line for a step body."""
        self._step_line(number, message, Level.NOTICE, paint)

    def step_output(
        self, number: int, completed: Completed, *, paint: Palette | None = None
    ) -> None:
        """Write a finished child's two streams, each line on its own stream.

        The child's text is passed through unchanged, so a tool's own findings
        read as it wrote them and only the marker is added.
        """
        active = paint if paint is not None else palette()
        for stream, text in (
            (sys.stdout, completed.stdout),
            (sys.stderr, completed.stderr),
        ):
            for line in text.splitlines():
                _write(stream, self._marked(number, line, active) + "\n")

    def raw(self, text: str, *, stream: TextIO | None = None) -> None:
        """Write a child's own text unchanged, as the shell let a tool write it."""
        _write(sys.stdout if stream is None else stream, text)

    def blank(self) -> None:
        """Write the one empty line a report block puts around a failure."""
        _write(sys.stdout, "\n")

    def marker_text(self, number: int, paint: Palette) -> str:
        """Return the dim ``[step NN]`` marker a streamed line carries."""
        return paint.paint(Style.DIM, f"[step {number:02d}]")

    def capture(
        self,
        capture: Capture,
        *,
        paint: Palette,
        marker: int | None = None,
        stream: TextIO | None = None,
    ) -> None:
        """Write one step's captured output, highlighting its header line.

        the runner wrote the header into the step's capture and
        recoloured every ``=== `` line while replaying, so a replay reads the
        same bytes as a live section. ``marker`` prefixes each line with the
        step's F2 marker, which is what ``--verbose`` streams; ``stream``
        chooses where the replayed lines go, stderr for a live stream and stdout
        for the summary.
        """
        target = sys.stdout if stream is None else stream
        prefix = "" if marker is None else self.marker_text(marker, paint) + " "
        for line in (capture.header, *capture.lines):
            painted = _section(line, paint) if line.startswith("=== ") else line
            _write(target, prefix + painted + "\n")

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

    def failure(self, numbers: Sequence[int], *, paint: Palette) -> None:
        """Write the closing failure pair: the F1 error line and the failed list."""
        listed = " ".join(str(number) for number in numbers)
        self.error(f"some checks failed: steps {listed}", paint=paint)
        _write(sys.stdout, f"  Failed steps: {listed}\n")

    def summary[ContextT](
        self,
        outcomes: Sequence[Outcome[ContextT]],
        *,
        paint: Palette,
        wall_seconds: float,
        captures: Mapping[int, Capture] | None = None,
        replay: Callable[[Outcome[ContextT], Capture], bool] | None = None,
    ) -> None:
        """Write the F4 table, the replays the rules call for, and the verdict.

        ``captures`` and ``replay`` are a command's choice: a command that
        captures its steps' output decides which captures the summary carries,
        and a command that lets its steps write live passes neither.
        """
        ordered = sorted(outcomes, key=lambda outcome: outcome.step.number)
        _write(sys.stdout, "\n")
        for outcome in ordered:
            _write(sys.stdout, self.row_text(outcome, paint) + "\n")
            if captures is None or replay is None:
                continue
            capture = captures.get(outcome.step.number)
            if capture is not None and replay(outcome, capture):
                self.capture(capture, paint=paint)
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
        failed = [
            outcome.step.number for outcome in ordered if outcome.status is Status.FAIL
        ]
        if failed:
            self.failure(failed, paint=paint)
            return
        self.message("all checks passed.", paint=paint)

    def _level(self, message: str, level: Level, paint: Palette | None) -> None:
        """Write one F1 line at ``level``, on the stream that level selects."""
        emit(
            self.command,
            message,
            level=level,
            palette=paint if paint is not None else palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )

    def _step_line(
        self, number: int, message: str, level: Level | None, paint: Palette | None
    ) -> None:
        """Write one F1 line for a step body, marked where the reporter marks."""
        active = paint if paint is not None else palette()
        line = format_message(self.command, message, level=level, paint=active)
        stream = sys.stderr if level in _STDERR_LEVELS else sys.stdout
        _write(stream, self._marked(number, line, active) + "\n")

    def _marked(self, number: int, line: str, paint: Palette) -> str:
        """Return ``line`` under the step marker when this reporter marks lines."""
        return format_step_marker(number, line, paint=paint) if self.marker else line


def _write(stream: TextIO, text: str) -> None:
    """Write one reporter line through the console's one encoding policy.

    Every row carries a check mark or a cross, and a Windows console encodes as
    cp1252, which has neither: the raw write raised and ended a run that had
    already done its work. :func:`forward_text` replaces what the console cannot
    carry and flushes, so a step's two streams keep their order.
    """
    forward_text(stream, text)


def _section(line: str, paint: Palette) -> str:
    """Return a captured header line recoloured as the F3 section it spells."""
    title = line.removeprefix("=== ")
    if title.endswith(" ==="):
        title = title.removesuffix(" ===")
    return format_section(title, paint=paint)


def _duration(seconds: float) -> str:
    """Return a duration in the shell runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"

"""The F2 and F3 lines and the F4 summary table ``nucleus check`` writes.

The renderer is :class:`nucleus.core.steps.Reporter`; this module is the check
command's façade over it, so a step body names ``report.print_step_message``
and never decides how an F1 line is built. Every line carries ``check:`` and a
step's lines carry the ``[step NN]`` marker as they are written.
"""

from collections.abc import Sequence

from nucleus.core.output import Palette
from nucleus.core.process import Completed
from nucleus.core.steps import Outcome, Reporter, Step
from nucleus_check.registration import StepContext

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

"""The reporter every line ``nucleus check`` writes carries."""
_REPORTER = Reporter("check")


def print_header(
    step: Step[StepContext], paint: Palette, *, state: str | None = None
) -> None:
    """Write the F3 header that opens one step, preceded by a blank line."""
    _REPORTER.header(step, paint, state=state)


def print_step_message(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line: the dim marker, then the message the step reports."""
    _REPORTER.step_message(context.number, message, paint=paint)


def print_step_error(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 error, on stderr where errors belong."""
    _REPORTER.step_error(context.number, message, paint=paint)


def print_step_notice(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 notice, on stdout where notices belong."""
    _REPORTER.step_notice(context.number, message, paint=paint)


def print_step_warning(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F2 line carrying an F1 warning, on stderr where warnings belong."""
    _REPORTER.step_warning(context.number, message, paint=paint)


def print_step_output(
    context: StepContext, completed: Completed, *, paint: Palette | None = None
) -> None:
    """Write a finished child's two streams as F2 lines, each on its own stream."""
    _REPORTER.step_output(context.number, completed, paint=paint)


def print_summary(
    outcomes: Sequence[Outcome[StepContext]],
    *,
    paint: Palette,
    wall_seconds: float,
) -> None:
    """Write the F4 table, the two totals, and the run's closing verdict."""
    _REPORTER.summary(outcomes, paint=paint, wall_seconds=wall_seconds)

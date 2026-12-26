"""The F1 lines and F4 summary table ``nucleus check`` writes.

The renderer is :class:`nucleus.core.steps.Reporter`; this module is the check
command's façade over it, so a step body names ``report.print_step_message`` and
never decides how an F1 line is built. Every step body's lines carry the
context's own label.
"""

from collections.abc import Sequence

from nucleus.core.output import Palette
from nucleus.core.process import Completed
from nucleus.core.steps import Outcome, Reporter
from nucleus_check.registration import StepContext

"""Public API of this module."""
__all__ = (
    "print_step_error",
    "print_step_message",
    "print_step_notice",
    "print_step_output",
    "print_step_warning",
    "print_summary",
)

"""The reporter every line ``nucleus check`` writes carries."""
_REPORTER = Reporter("check")


def print_step_message(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one unlevelled F1 line under the step's own label."""
    _REPORTER.message(message, label=context.label, paint=paint)


def print_step_error(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 error line under the step's own label."""
    _REPORTER.error(message, label=context.label, paint=paint)


def print_step_notice(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 notice line under the step's own label."""
    _REPORTER.notice(message, label=context.label, paint=paint)


def print_step_warning(
    context: StepContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 warning line under the step's own label."""
    _REPORTER.warning(message, label=context.label, paint=paint)


def print_step_output(
    context: StepContext, completed: Completed, *, paint: Palette | None = None
) -> None:
    """Write a hidden child's output on failure, labelled with the step."""
    for line in completed.stdout.splitlines():
        _REPORTER.message(line, label=context.label, paint=paint)
    for line in completed.stderr.splitlines():
        _REPORTER.error(line, label=context.label, paint=paint)


def print_summary(
    outcomes: Sequence[Outcome[StepContext]],
    *,
    paint: Palette,
    wall_seconds: float,
) -> None:
    """Write the F4 table, the two totals, and the run's closing verdict."""
    _REPORTER.summary(outcomes, paint=paint, wall_seconds=wall_seconds)

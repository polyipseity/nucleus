"""The F1 lines ``nucleus test`` bodies write.

The renderer is :class:`nucleus.core.steps.Reporter`; this module is the test
command's façade over it, so a step body names ``report.print_step_message`` and
never decides how an F1 line is built. Command-level lines carry ``test:`` and a
step body's lines carry the context's own label.
"""

from nucleus.core.output import Palette
from nucleus.core.process import Completed
from nucleus.core.steps import Reporter
from nucleus_test.registration import RunContext

"""Public API of this module."""
__all__ = (
    "print_error",
    "print_message",
    "print_notice",
    "print_step_error",
    "print_step_message",
    "print_step_output",
    "print_step_warning",
)

"""The reporter every line ``nucleus test`` writes carries."""
_REPORTER = Reporter("test")


def print_message(message: str, *, paint: Palette | None = None) -> None:
    """Write one unlevelled F1 line, which is ``say``: ``test: <message>``."""
    _REPORTER.message(message, paint=paint)


def print_error(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 error line to stderr, which is ``error``."""
    _REPORTER.error(message, paint=paint)


def print_notice(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 notice line to stdout, which is ``notice``."""
    _REPORTER.notice(message, paint=paint)


def print_step_message(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one unlevelled F1 line under the step's own label."""
    _REPORTER.message(message, label=context.label, paint=paint)


def print_step_error(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 error line under the step's own label."""
    _REPORTER.error(message, label=context.label, paint=paint)


def print_step_warning(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 warning line under the step's own label."""
    _REPORTER.warning(message, label=context.label, paint=paint)


def print_step_output(
    context: RunContext, completed: Completed, *, paint: Palette | None = None
) -> None:
    """Write a hidden child's output on failure, labelled with the step."""
    for line in completed.stdout.splitlines():
        _REPORTER.message(line, label=context.label, paint=paint)
    for line in completed.stderr.splitlines():
        _REPORTER.error(line, label=context.label, paint=paint)

"""The F1 lines ``nucleus test`` bodies write.

The renderer is :class:`nucleus.core.steps.Reporter`; this module is the test
command's façade over it, so a step body names ``report.print_step_message`` and
never decides how an F1 line is built. Every line carries ``test:``, and a step's
own lines stay unmarked because the runner captures them and replays them under
the step's marker.
"""

from typing import TextIO

from nucleus.core.output import Palette
from nucleus.core.steps import Reporter
from nucleus_test.registration import RunContext

"""Public API of this module."""
__all__ = (
    "print_error",
    "print_message",
    "print_notice",
    "print_raw",
    "print_step_error",
    "print_step_message",
    "print_step_warning",
)

"""The reporter every line ``nucleus test`` writes carries."""
_REPORTER = Reporter("test", marker=False)


def print_message(message: str, *, paint: Palette | None = None) -> None:
    """Write one unlevelled F1 line, which is ``say``: ``test: <message>``."""
    _REPORTER.message(message, paint=paint)


def print_raw(text: str, *, stream: TextIO | None = None) -> None:
    """Write a child's own text unchanged, as the shell let a tool write it."""
    _REPORTER.raw(text, stream=stream)


def print_error(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 error line to stderr, which is ``error``."""
    _REPORTER.error(message, paint=paint)


def print_notice(message: str, *, paint: Palette | None = None) -> None:
    """Write one F1 notice line to stdout, which is ``notice``."""
    _REPORTER.notice(message, paint=paint)


def print_step_message(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one unlevelled F1 line for a step body, labelled ``test:``."""
    _REPORTER.step_message(context.number, message, paint=paint)


def print_step_error(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 error line for a step body."""
    _REPORTER.step_error(context.number, message, paint=paint)


def print_step_warning(
    context: RunContext, message: str, *, paint: Palette | None = None
) -> None:
    """Write one F1 warning line for a step body."""
    _REPORTER.step_warning(context.number, message, paint=paint)

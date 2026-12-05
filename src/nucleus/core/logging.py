"""structlog configuration that renders every record as one F1 line.

A log record and a console line therefore carry the same bytes for the same
command, level, and message.
"""

from collections.abc import Callable, Mapping
from functools import partial
from types import MappingProxyType
from typing import TextIO, cast

import structlog
from structlog import BoundLogger
from structlog.typing import EventDict, WrappedLogger

from nucleus.core.output import Level, Palette, format_message

"""Public API of this module."""
__all__ = ("LEVELS", "configure", "get_logger")


"""Severity per log method name, using the ``logging`` numbers for the names they share."""
LEVELS: Mapping[str, int] = MappingProxyType(
    {
        "critical": 50,
        "debug": 10,
        "dry_run": 25,
        "error": 40,
        "info": 20,
        "notice": 25,
        "warning": 30,
    }
)

"""The F1 marker each method name renders; a name absent here prints no marker."""
_F1_LEVELS: Mapping[str, Level] = MappingProxyType(
    {
        "dry_run": Level.DRY_RUN,
        "error": Level.ERROR,
        "notice": Level.NOTICE,
        "warning": Level.WARNING,
    }
)


def configure(
    *,
    command: str,
    stream: TextIO,
    palette: Palette,
    level: str = "info",
) -> None:
    """Send every log record to ``stream`` as an F1 line, dropping records below ``level``."""
    minimum = _severity(level)

    def render(logger: WrappedLogger, method_name: str, event_dict: EventDict) -> str:
        """Render one event dict as the F1 line ``format_message`` produces."""
        name = str(event_dict.pop("level"))
        severity = LEVELS.get(name)
        if severity is not None and severity < minimum:
            raise structlog.DropEvent
        if "event" not in event_dict:
            # WHY: a log call with no event is a caller bug, so it stays loud but
            # names the missing argument instead of raising a bare KeyError.
            raise ValueError(
                f"{method_name}() on {type(logger).__name__} has no event: "
                "a log call needs an event string"
            )
        return format_message(
            command,
            str(event_dict.pop("event")),
            level=_F1_LEVELS.get(name),
            paint=palette,
        )

    structlog.configure(
        processors=[structlog.processors.add_log_level, render],
        wrapper_class=BoundLogger,
        logger_factory=partial(_StreamLogger, stream),
    )


def get_logger(*names: str) -> BoundLogger:
    """Return the logger for ``names``, bound to the configured processors and stream."""
    # WHY: structlog.get_logger is annotated `-> Any`; this module is the one
    # place that pins the wrapper class it builds.
    return cast("BoundLogger", structlog.get_logger(*names))


class _StreamLogger:
    """The wrapped logger: any level method writes the line the processors rendered."""

    def __init__(self, stream: TextIO, *names: str) -> None:
        """Write to ``stream``; ``names`` are ignored because the F1 line names the command."""
        self._stream = stream

    def __getattr__(self, method_name: str) -> Callable[[str], None]:
        """Return the writer structlog calls for the level ``method_name``."""

        # WHY: structlog dispatches to `getattr(logger, method_name)`, so the F1
        # level names ("notice", "dry_run") need an attribute; every level writes
        # the one already-rendered string it is handed.
        def write(message: str) -> None:
            """Write one rendered F1 line."""
            self._stream.write(message + "\n")

        return write


def _severity(name: str) -> int:
    """Return the severity of the level ``name``, raising ``ValueError`` when unknown."""
    severity = LEVELS.get(name.lower())
    if severity is None:
        raise ValueError(f"unknown log level: {name}")
    return severity

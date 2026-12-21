"""Logging formatter that removes exception tracebacks from log output."""

import logging
from typing import override

"""Public API of this module."""
__all__ = ("NoTracebackFormatter",)


class NoTracebackFormatter(logging.Formatter):
    """Formatter that strips tracebacks from exception log records."""

    @override
    def format(self, record: logging.LogRecord) -> str:
        """Format the record with exception and stack details cleared."""
        record.exc_info = None
        record.stack_info = None
        return super().format(record)

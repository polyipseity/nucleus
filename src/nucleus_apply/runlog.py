"""The one apply run log and the console tee that feeds it.

A run log owns one append-only file under the USER log root. While it is active
it replaces ``sys.stdout`` and ``sys.stderr`` with flushing tees, so every F1
line and every shown child line lands in the log exactly once, in order, and a
crash still leaves the completed prefix. Stream output a hidden stage suppresses
is written to the same path by :class:`nucleus.core.stream.Report`; lines that
must stay console-only bypass the tee through :meth:`RunLog.console_only`.

The file stops growing at :data:`nucleus.core.logs_settings.RUN_LOG_LIMIT`, which
the same one writer counts the dropped bytes for, so the console keeps printing
past the cap while the log does not.
"""

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self, TextIO, cast

from nucleus.core import logs_settings
from nucleus_apply import console, env

"""Public API of this module."""
__all__ = ("RunLog", "tee")

"""The UTC timestamp format the log name carries."""
_STAMP = "%Y%m%dT%H%M%SZ"

"""The label the run log's closing line carries."""
_LABEL = "apply"


class RunLog:
    """One apply run's append-only log file with its console tee active."""

    def __init__(self, path: Path, out: TextIO, err: TextIO) -> None:
        """Hold the log path and the console streams the tee wraps."""
        self.path = path
        self._out = out
        self._err = err
        self._lock = threading.RLock()
        self._handle: logs_settings.CappedLog | None = None
        self._previous_out: TextIO | None = None
        self._previous_err: TextIO | None = None

    @classmethod
    def create(cls, root: Path) -> RunLog:
        """Create a run log path under ``env.log_dir(root)`` for this moment."""
        stamp = datetime.now(UTC).strftime(_STAMP)
        return cls(env.log_dir(root) / f"apply-{stamp}.log", sys.stdout, sys.stderr)

    def __enter__(self) -> Self:
        """Open the log file under the run-log cap and install the console tee.

        Raises:
            console.ApplyError: When the log cannot be claimed, so the run stops with
                the command's own error type rather than an unexplained one.
        """
        try:
            self._handle = logs_settings.claim(self.path, _LABEL)
        except logs_settings.LoggingDefaultError as error:
            # WHY the command's own type: the POSIX boundary prints a traceback for
            # every exception type it does not recognise, and an unreadable logging
            # default is a condition the run reports, not a crash it survives.
            raise console.ApplyError(str(error)) from error
        self._previous_out = sys.stdout
        self._previous_err = sys.stderr
        # WHY: the tee implements the console write and stream-query surface sys.stdout uses.
        sys.stdout = cast(TextIO, tee(self._out, self._handle, self._lock))
        sys.stderr = cast(TextIO, tee(self._err, self._handle, self._lock))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Restore the console streams and close the log file."""
        del exc_type, exc, traceback
        if self._previous_out is not None:
            sys.stdout = self._previous_out
        if self._previous_err is not None:
            sys.stderr = self._previous_err
        handle = self._handle
        self._handle = None
        if handle is not None:
            handle.close()

    def console_only(self, text: str, *, stderr: bool = False) -> None:
        """Write ``text`` to the console without appending it to the run log."""
        stream = self._err if stderr else self._out
        with self._lock:
            stream.write(text)
            stream.flush()

    def write_log_only(self, text: str) -> None:
        """Write ``text`` to the log without writing it to the console."""
        handle = self._handle
        if handle is None:
            return
        with self._lock:
            handle.write(text)
            handle.flush()


class tee:
    """A console stream that also appends every write to the run log."""

    def __init__(
        self,
        sink: TextIO,
        log: logs_settings.CappedLog,
        lock: threading.RLock | None = None,
    ) -> None:
        """Wrap ``sink`` and mirror every write into the capped run log ``log``."""
        self._sink = sink
        self._log = log
        self._lock = lock if lock is not None else threading.RLock()

    def write(self, text: str) -> int:
        """Write ``text`` to the console and the log, flushing both."""
        with self._lock:
            written = self._sink.write(text)
            self._log.write(text)
            self._sink.flush()
            self._log.flush()
            return written

    def flush(self) -> None:
        """Flush both the console and the log."""
        with self._lock:
            self._sink.flush()
            self._log.flush()

    def isatty(self) -> bool:
        """Report whether the wrapped console is a terminal."""
        return self._sink.isatty()

    @property
    def encoding(self) -> str:
        """Return the wrapped console encoding."""
        return self._sink.encoding

    @property
    def errors(self) -> str | None:
        """Return the wrapped console error handler."""
        return self._sink.errors

    def fileno(self) -> int:
        """Return the wrapped console descriptor."""
        return self._sink.fileno()

    def writable(self) -> bool:
        """Report that the tee accepts writes."""
        return True

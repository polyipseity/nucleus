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

import re
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self, TextIO, cast

from nucleus.core import logs_settings
from nucleus_apply import console, env

"""Public API of this module."""
__all__ = ("RunLog", "RunLogError", "tee")

"""The UTC timestamp format the log name carries."""
_STAMP = "%Y%m%dT%H%M%SZ"

"""The label the run log's closing line carries."""
_LABEL = "apply"

"""The CSI sequences stripped from a log line, covering SGR colour and erase-line."""
_CSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class RunLogError(Exception):
    """A console write carrying a bare escape byte the run log refuses to store."""


class _PlainLines:
    """Turn console writes into plain complete log lines."""

    def __init__(self, log: logs_settings.CappedLog) -> None:
        """Write complete lines into ``log`` and hold the pending partial line."""
        self._log = log
        self._pending = ""
        self._row = False

    def write(self, text: str) -> int:
        """Buffer ``text`` and write every complete plain line it finishes."""
        if not text:
            return 0
        *complete, tail = text.split("\n")
        # WHY: a row write opens with a carriage return and is console-only, so
        # the row a newline finishes is dropped instead of logged.
        row = text.startswith("\r")
        for segment in complete:
            self._merge(segment, row=row)
            row = False
            line, self._pending = self._pending, ""
            transient, self._row = self._row, False
            if not transient:
                self._write_line(line)
        self._merge(tail, row=row)
        return len(text)

    def _merge(self, segment: str, *, row: bool = False) -> None:
        """Fold one newline-free ``segment`` into the pending line.

        ``row`` marks a segment that opens a console row write: a row write is
        console-only, so its text stays out of the log and replaces any pending
        partial line rather than gluing onto it.
        """
        if row:
            self._pending = segment.rsplit("\r", 1)[-1]
            self._row = True
        elif "\r" in segment:
            # WHY: everything before the last carriage return was overwritten on
            # the console and stays out of the log.
            self._pending = segment.rsplit("\r", 1)[-1]
            self._row = False
        elif self._row:
            # WHY: the row write is console-only, so the complete line after it
            # drops the pending row prefix instead of gluing the row onto it.
            self._pending = segment
            self._row = False
        else:
            self._pending += segment

    def _write_line(self, line: str) -> None:
        """Write one line with every CSI sequence removed and no escape byte left."""
        plain = _CSI.sub("", line)
        if "\x1b" in plain:
            raise RunLogError("a bare escape byte reached the run log")
        self._log.write(plain + "\n")

    def flush(self) -> None:
        """Flush the log file without writing the pending partial line."""
        self._log.flush()

    def close(self) -> None:
        """Drop the pending partial line and flush the log file."""
        self._pending = ""
        self._row = False
        self._log.flush()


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
        self._tees: list[tee] = []

    @classmethod
    def create(cls, root: Path) -> RunLog:
        """Create a run log path under ``env.log_dir(root)`` for this moment."""
        stamp = datetime.now(UTC).strftime(_STAMP)
        return cls(env.log_dir(root) / f"apply-{stamp}.log", sys.stdout, sys.stderr)

    def __enter__(self) -> Self:
        """Open the log file under the run-log cap and install the console tee.

        Raises:
            console.ApplyError: When the log file cannot be opened or appended to, so
                the run stops with the command's own error type.
        """
        try:
            self._handle = logs_settings.claim(self.path, _LABEL)
        except OSError as error:
            # WHY the command's own type: opening the run log is the command's own
            # step, so a failure there is the command's error naming the log and its
            # reason rather than an ``OSError`` escaping to the boundary.
            raise console.ApplyError(str(error)) from error
        self._previous_out = sys.stdout
        self._previous_err = sys.stderr
        # WHY: the tee implements the console write and stream-query surface sys.stdout uses.
        out_tee = tee(self._out, self._handle, self._lock)
        err_tee = tee(self._err, self._handle, self._lock)
        self._tees = [out_tee, err_tee]
        sys.stdout = cast(TextIO, out_tee)
        sys.stderr = cast(TextIO, err_tee)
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
        tees = self._tees
        self._tees = []
        for stream_tee in tees:
            stream_tee.close()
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
        self._lines = _PlainLines(log)
        self._lock = lock if lock is not None else threading.RLock()

    def write(self, text: str) -> int:
        """Write ``text`` to the console and the plain complete lines to the log."""
        with self._lock:
            written = self._sink.write(text)
            self._lines.write(text)
            self._sink.flush()
            self._lines.flush()
            return written

    def flush(self) -> None:
        """Flush both the console and the log."""
        with self._lock:
            self._sink.flush()
            self._lines.flush()

    def close(self) -> None:
        """Drop the pending partial log line so a cut transient never lands on disk."""
        with self._lock:
            self._lines.close()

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

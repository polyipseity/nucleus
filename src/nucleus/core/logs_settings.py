"""The logging-default reader the commands share, and the run logs.

``nucleus logs rotate`` takes its threshold from ``maxSize`` in
``src/nucleus_svc/services.schema.json``, and this module is the reader every
command shares, so two commands cannot disagree about one field's name, its
scalar rendering, or its warning. The reader has two modes: ``nucleus logs`` and
``nucleus apply`` read it tolerantly and keep a built-in fallback with a warning,
while ``nucleus gc`` reads it strictly and abandons the run on the same faults.

The run log file the apply console tee and the hidden-stage reporter both append
to is handed out here as well: its byte budget, the bytes it drops, and the one
closing line that reports both numbers. That budget is ``RUN_LOG_LIMIT`` rather
than the rotation threshold above, because a run log never rotates: the
threshold for one service log would drop exactly the failure summary a long
apply produces. Both jobs live in one module because it sits in ``nucleus.core``,
which is the only package both callers may import.
"""

import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO, cast

from nucleus.core import jsonio, output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ROTATION_MAX_SIZE",
    "RUN_LOG_LIMIT",
    "CappedLog",
    "LoggingDefaultError",
    "claim",
    "join",
    "logging_default",
    "run_log_limit",
)

"""The command name every line of this module reports under."""
_COMMAND = "logs"

"""The schema keys between the document root and one logging default."""
_LOGGING = ("definitions", "loggingEntry", "properties")

"""The schema every logging default comes from, under the checkout."""
_SCHEMA = Path("src") / "nucleus_svc" / "services.schema.json"

"""The built-in fallback size one service log rotates at, which the schema's shipped ``maxSize`` default replaces on a healthy checkout."""
ROTATION_MAX_SIZE = 10_000_000

"""The byte budget every run log stops growing at, which no schema value moves."""
RUN_LOG_LIMIT = 10_000_000


class LoggingDefaultError(Exception):
    """A logging default the schema cannot supply, or supplies in a shape no field can use."""


class CappedLog:
    """One log file whose byte budget and dropped-byte count every writer shares."""

    def __init__(self, path: Path, limit: int, label: str) -> None:
        """Append to ``path`` under ``limit`` bytes, ``label`` naming it when it caps."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._key = path.resolve()
        self._limit = limit
        self._label = label
        self._lock = threading.RLock()
        # WHY no newline translation: the budget counts the UTF-8 bytes of the
        # text, so the file must hold exactly those bytes rather than CRLF pairs
        # on Windows.
        self._handle: TextIO | None = path.open("a", encoding="utf-8", newline="")
        # WHY the size already on disk: the file is appended to, so what an
        # earlier writer left there is already spent against the same limit.
        self._used = path.stat().st_size
        self._dropped = 0
        self._holders = 0

    @property
    def key(self) -> Path:
        """Return the resolved path every writer of this log is keyed by."""
        return self._key

    def hold(self) -> CappedLog:
        """Count one more writer of this log and return it."""
        with self._lock:
            self._holders += 1
            return self

    def write(self, text: str) -> None:
        """Append ``text`` when all of it fits the budget, else count it as dropped bytes.

        WHY a whole write rather than a truncated one: half a line would misreport
        what the run printed, while the closing line names every byte that was lost.
        """
        size = len(text.encode("utf-8"))
        with self._lock:
            handle = self._handle
            if handle is None:
                raise ValueError(f"the run log {self._key} is already closed")
            if self._used + size > self._limit:
                self._dropped += size
                return
            handle.write(text)
            self._used += size

    def flush(self) -> None:
        """Flush the file, doing nothing once the closing line has closed it."""
        # WHY no error after closing: a console stream may still be flushed while
        # the process shuts down, and the file it mirrored into is already complete.
        with self._lock:
            if self._handle is not None:
                self._handle.flush()

    def close(self) -> None:
        """Release one writer, writing the closing line and closing the file at the last."""
        with self._lock:
            if self._holders > 1:
                self._holders -= 1
                return
            self._holders = 0
            handle = self._handle
            self._handle = None
            if handle is None:
                return
            try:
                if self._dropped > 0:
                    # WHY past the limit: the closing line reports the cap, so it
                    # is not part of the body the cap governs.
                    handle.write(
                        f"{self._label}: log capped at {self._limit} bytes,"
                        f" {self._dropped} byte(s) dropped\n"
                    )
                handle.flush()
            finally:
                handle.close()
                with _LOGS_LOCK:
                    _LOGS.pop(self._key, None)


"""Every run log this process holds open, keyed by the path its writers resolved."""
_LOGS: dict[Path, CappedLog] = {}

"""The lock every lookup, insert, and removal in ``_LOGS`` takes."""
_LOGS_LOCK = threading.Lock()


def claim(path: Path, label: str) -> CappedLog:
    """Return the run log for ``path``, opening it under ``RUN_LOG_LIMIT``.

    Every writer that asks for the same path while it is open receives this one
    log, so the budget, the dropped-byte count, and the closing line are shared,
    and ``label`` names the log in that line.
    """
    key = path.resolve()
    with _LOGS_LOCK:
        # WHY the lookup and the open share the lock: two writers can claim one
        # path at once, and only the one whose lookup finds nothing may open the
        # file and its budget.
        existing = _LOGS.get(key)
        if existing is None:
            existing = CappedLog(path, run_log_limit(), label)
            _LOGS[key] = existing
    # WHY the hold outside the registry lock: a close takes the log's own lock
    # and then the registry lock, so taking them in the other order here would
    # deadlock the two.
    return existing.hold()


def join(path: Path) -> CappedLog | None:
    """Return the open run log at ``path`` counting one more writer, or ``None``.

    A path no run log holds stays a plain append, so a command that logs without
    capping a size keeps the behaviour it had.
    """
    with _LOGS_LOCK:
        log = _LOGS.get(path.resolve())
    return None if log is None else log.hold()


def logging_default(
    root: Path | None,
    field: str,
    fallback: str,
    command: str = _COMMAND,
    *,
    strict: bool = False,
) -> str:
    """Return the schema default of ``field`` as text, or ``fallback`` with a warning.

    ``root`` is the checkout the caller resolved, and ``None`` is a checkout it
    could not resolve.

    Two modes read the one schema. Tolerant mode, the default, warns under
    ``command`` and answers ``fallback`` when the checkout is unresolvable, the
    schema is missing or unreadable, or the schema carries no default. Strict mode
    raises :class:`LoggingDefaultError` for those instead of warning, so a caller
    that cannot continue on a built-in value abandons the run rather than guessing.
    A default that is ``null`` or ``false`` means ``fallback`` in both modes, and a
    default of any other non-scalar shape raises in both.

    Raises:
        LoggingDefaultError: When the default ``field`` names is not a scalar, or
            when ``strict`` is set and the schema cannot supply one at all.
    """
    value = _value(root, field, fallback, command, strict)
    return fallback if value is None else _scalar_text(value, field)


def run_log_limit() -> int:
    """Return the byte budget one run log stops growing at."""
    # WHY not the schema's ``maxSize``: that property is the rotation threshold of
    # one service log, and a run log never rotates, so its shipped 1,000,000 bytes
    # would drop exactly the failure summary a long apply produces.
    return RUN_LOG_LIMIT


def _value(
    root: Path | None, field: str, fallback: str, command: str, strict: bool
) -> jsonio.JSON | None:
    """Return the schema default of ``field``, warning or raising when there is none to return.

    A default that is ``null`` or ``false`` counts as an absent one, because a
    falsy threshold is no threshold, and it falls back in both modes.
    """
    if root is None:
        _strict_only(strict, f"{field} default unreadable: no repo root resolved")
        _warn(
            command,
            f"repo root unresolvable; using the built-in {field} default {fallback}",
        )
        return None
    schema = root / _SCHEMA
    if not schema.is_file():
        _strict_only(strict, f"{field} default unreadable: {schema} not found")
        _warn(
            command,
            f"services.schema.json not found; using the built-in {field} default"
            f" {fallback}",
        )
        return None
    try:
        document = jsonio.read(schema)
    except (OSError, ValueError) as error:
        _strict_only(strict, f"{field} default unreadable: {schema} ({error})")
        _warn(
            command,
            f"services.schema.json is unreadable ({error}); using the built-in"
            f" {field} default {fallback}",
        )
        return None
    declared, node = _logging_default(document, field)
    if not declared:
        _strict_only(
            strict,
            f"{field} default unreadable: {schema} carries no {field} default",
        )
    if not declared or node is None or node is False:
        _warn(
            command,
            f"services.schema.json has no {field} default; using the built-in"
            f" default {fallback}",
        )
        return None
    return node


def _logging_default(document: jsonio.JSON, field: str) -> tuple[bool, jsonio.JSON]:
    """Return whether the schema declares a ``field`` default, and the value it carries."""
    node: jsonio.JSON = document
    for key in (*_LOGGING, field, "default"):
        object_node = _object(node)
        if object_node is None or key not in object_node:
            return False, None
        node = object_node[key]
    return True, node


def _strict_only(strict: bool, message: str) -> None:
    """Raise ``message`` when the read is strict, leaving the tolerant caller its warning."""
    if strict:
        raise LoggingDefaultError(message)


def _scalar_text(value: jsonio.JSON, field: str) -> str:
    """Return ``value`` as the scalar text a rotation flag is passed as."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    raise LoggingDefaultError(
        f"services.schema.json {field} default is not a scalar: {value!r}"
    )


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _warn(command: str, message: str) -> None:
    """Write one warning line under ``command``'s name."""
    output.emit(
        command,
        message,
        level=Level.WARNING,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

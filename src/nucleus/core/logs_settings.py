"""The one reader of the logging defaults the services schema carries.

``nucleus logs rotate`` and the apply run log both take their size limit from
the same property of ``src/nucleus_svc/services.schema.json``, so the two cannot
disagree about when a log stops growing. The checkout is probed once per
process: a command reads at most a handful of fields, and the root cannot change
underneath it.

The run log file the apply console tee and the hidden-stage reporter both append
to is handed out here as well: its byte budget, the bytes it drops, and the one
closing line that reports both numbers are the setting above applied to one file.
Both jobs live in one module because it sits in ``nucleus.core``, which is the
only package both callers may import.
"""

import functools
import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO, cast

from nucleus.core import jsonio, output, repo
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "RUN_LOG_LIMIT",
    "CappedLog",
    "LoggingDefaultError",
    "checkout",
    "claim",
    "join",
    "logging_default",
    "run_log_limit",
)

"""The command name every line of this module reports under."""
_COMMAND = "logs"

"""The size field the run-log cap and the rotation threshold both read."""
_SIZE = "maxSize"

"""The schema keys between the document root and one logging default."""
_LOGGING = ("definitions", "loggingEntry", "properties")

"""The schema every logging default comes from, under the checkout."""
_SCHEMA = Path("src") / "nucleus_svc" / "services.schema.json"

"""The run-log cap when the schema supplies none, in bytes."""
RUN_LOG_LIMIT = 10_000_000

"""The form the fallback takes inside the warning text."""
_FALLBACK_TEXT = str(RUN_LOG_LIMIT)


class LoggingDefaultError(Exception):
    """A logging default the schema carries is not the shape its field needs."""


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
    """Return the run log for ``path``, opening it under the limit the schema names.

    Every writer that asks for the same path while it is open receives this one
    log, so the budget, the dropped-byte count, and the closing line are shared,
    and ``label`` names the log in that line and the command a degraded read
    reports under.
    """
    key = path.resolve()
    with _LOGS_LOCK:
        existing = _LOGS.get(key)
    if existing is not None:
        return existing.hold()
    # WHY the limit is read outside the lock: reading it can warn, and a warning
    # writes to a console a tee mirrors into another log, so holding the registry
    # lock across it would let one claim wait on another run log's close.
    limit = run_log_limit(label)
    with _LOGS_LOCK:
        # WHY the second lookup: two writers can claim one path at once, and only
        # the one whose lookup finds nothing may open the file and its budget.
        existing = _LOGS.get(key)
        if existing is None:
            existing = CappedLog(path, limit, label)
            _LOGS[key] = existing
    return existing.hold()


def join(path: Path) -> CappedLog | None:
    """Return the open run log at ``path`` counting one more writer, or ``None``.

    A path no run log holds stays a plain append, so a command that logs without
    capping a size keeps the behaviour it had.
    """
    with _LOGS_LOCK:
        log = _LOGS.get(path.resolve())
    return None if log is None else log.hold()


@functools.cache
def checkout() -> Path | None:
    """Return the checkout the schema is read from, or ``None`` when none resolves.

    WHY memoized: one probe per process rather than one per reader call, and the
    root a process resolved cannot differ between two reads of the same schema.
    """
    try:
        return repo.repository_root()
    except repo.RepositoryError:
        return None


def logging_default(
    root: Path | None, field: str, fallback: str, command: str = _COMMAND
) -> str:
    """Return the schema default of ``field`` as text, or ``fallback`` with a warning.

    ``root`` is the checkout the caller resolved, and ``None`` is a checkout it
    could not resolve. A missing, unreadable, or defaultless schema warns under
    ``command`` and answers ``fallback``, while a default of the wrong shape raises.
    """
    value = _value(root, field, fallback, command)
    return fallback if value is None else _scalar_text(value, field)


def run_log_limit(command: str = _COMMAND) -> int:
    """Return the run-log cap in bytes, or the built-in limit with a warning.

    ``command`` is the name a degraded read reports under, since the run log is a
    reader in the command that opened it rather than in ``nucleus logs``.
    """
    value = _value(checkout(), _SIZE, _FALLBACK_TEXT, command)
    return RUN_LOG_LIMIT if value is None else _integer(value)


def _value(
    root: Path | None, field: str, fallback: str, command: str
) -> jsonio.JSON | None:
    """Return the schema default of ``field``, warning when there is none to return.

    A default that is ``null`` or ``false`` counts as an absent one, because a
    falsy threshold is no threshold.
    """
    if root is None:
        _warn(
            command,
            f"repo root unresolvable; using the built-in {field} default {fallback}",
        )
        return None
    schema = root / _SCHEMA
    if not schema.is_file():
        _warn(
            command,
            f"services.schema.json not found; using the built-in {field} default"
            f" {fallback}",
        )
        return None
    try:
        document = jsonio.read(schema)
    except (OSError, ValueError) as error:
        _warn(
            command,
            f"services.schema.json is unreadable ({error}); using the built-in"
            f" {field} default {fallback}",
        )
        return None
    node = _logging_default(document, field)
    if node is None or node is False:
        _warn(
            command,
            f"services.schema.json has no {field} default; using the built-in"
            f" default {fallback}",
        )
        return None
    return node


def _logging_default(document: jsonio.JSON, field: str) -> jsonio.JSON:
    """Return the logging default of ``field``, or ``None`` when the schema has none."""
    node: jsonio.JSON = document
    for key in (*_LOGGING, field, "default"):
        object_node = _object(node)
        if object_node is None or key not in object_node:
            return None
        node = object_node[key]
    return node


def _scalar_text(value: jsonio.JSON, field: str) -> str:
    """Return ``value`` as the scalar text a rotation flag is passed as."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    raise LoggingDefaultError(
        f"services.schema.json {field} default is not a scalar: {value!r}"
    )


def _integer(value: jsonio.JSON) -> int:
    """Return ``value`` as the byte count the run log stops at."""
    # WHY the bool exclusion: ``True`` is an ``int`` in Python and would silently
    # become a one-byte cap.
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise LoggingDefaultError(
        f"services.schema.json {_SIZE} default is not an integer: {value!r}"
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

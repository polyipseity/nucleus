"""Log identities, their live files, and the archive namespace they share.

A live log is ``<name>.log``; rotation renames history to ``<name>.<N>.log``
and, when compression is on, ``<name>.<N>.log.gz``. A live name carrying a dot
followed by a digit would land in that history namespace, which is why
:func:`validate_name` refuses it.
"""

import importlib
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

from nucleus.core import fs
from nucleus_logs import console

"""Public API of this module."""
__all__ = (
    "append_line",
    "archive_paths",
    "is_archive_shaped",
    "list_names",
    "live_path",
    "validate_name",
)

"""The characters a log name may carry."""
_ALLOWED = re.compile(r"[A-Za-z0-9._-]+")

"""The archive marker in a live name: a dot followed by a digit, anywhere."""
_ARCHIVE_MARKER = re.compile(r"\.[0-9]")

"""The leading digits of an archive's sequence number."""
_SEQUENCE = re.compile(r"[0-9]+")

"""The lock mode that waits for the byte range, as ``msvcrt.LK_LOCK`` defines it."""
_LK_LOCK = 1

"""The lock mode that releases it, as ``msvcrt.LK_UNLCK`` defines it."""
_LK_UNLCK = 0


def validate_name(name: str) -> None:
    """Refuse a log name that is not a bare filename inside the log root.

    Raises:
        LogsError: When ``name`` leaves the allowed character set or carries an
            archive marker.
    """
    if not _ALLOWED.fullmatch(name):
        raise console.LogsError(
            f"invalid log name '{name}' (allowed: A-Z a-z 0-9 . _ -)"
        )
    if _ARCHIVE_MARKER.search(name):
        raise console.LogsError(
            f"invalid log name '{name}': a dot followed by a digit collides with "
            "the archive name <base>.<N>.log"
        )


def is_archive_shaped(base: str) -> bool:
    """Return whether ``base`` (a name without ``.log``) collides with archive history."""
    return _ARCHIVE_MARKER.search(base) is not None


def live_path(directory: Path, name: str) -> Path:
    """Return the live file for an already validated log name."""
    return directory / f"{name}.log"


def append_line(directory: Path, name: str, line: str) -> None:
    """Append one complete ``line`` plus newline to the live log in one write.

    Lone surrogates are escaped so the appended bytes stay valid UTF-8.

    Raises:
        console.LogsError: When the name is invalid or the write is short.
    """
    validate_name(name)
    payload = line.encode("utf-8", errors="backslashreplace") + b"\n"
    fs.ensure_dir(directory)
    path = live_path(directory, name)
    descriptor = os.open(path, _append_flags(), 0o644)
    try:
        _lock(descriptor)
        try:
            written = os.write(descriptor, payload)
        finally:
            _unlock(descriptor)
    finally:
        os.close(descriptor)
    if written != len(payload):
        raise console.LogsError(
            f"short write to '{path}': {written} of {len(payload)} bytes"
        )


def _append_flags() -> int:
    """Return binary append flags so Windows keeps exact LF log newlines."""
    binary = getattr(os, "O_BINARY", 0)
    if not isinstance(binary, int):
        raise TypeError("os.O_BINARY must be an integer")
    return os.O_WRONLY | os.O_APPEND | os.O_CREAT | binary


def _lock(descriptor: int) -> None:
    """Serialize this append against every other one on Windows.

    WHY: ``O_APPEND`` makes one ``write`` atomic on POSIX, but the Windows C
    runtime seeks to the end before each write, so two appenders that opened the
    file at the same offset overwrite each other and events are lost. A lock on
    the file itself serializes them; Windows allows locking past the end of the
    file, every appender here locks the same first byte, and the POSIX hosts
    need nothing because their append already is atomic.
    """
    if sys.platform == "win32":
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt_locking()(descriptor, _LK_LOCK, 1)


def _unlock(descriptor: int) -> None:
    """Release the append lock ``_lock`` took, where one was taken.

    WHY the seek: ``msvcrt.locking`` locks relative to the current position, and
    the write left it at the end, so releasing the same first byte needs the
    position put back first. An unlock of a range that is not held raises.
    """
    if sys.platform == "win32":
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt_locking()(descriptor, _LK_UNLCK, 1)


def _msvcrt_locking() -> Callable[[int, int, int], object]:
    """Return ``msvcrt.locking``, which only the Windows runtime provides.

    WHY the cast: the standard module is Windows-only, so no POSIX typeshed
    describes its locking member, which locks a byte range on a descriptor.
    """
    module = importlib.import_module("msvcrt")
    return cast(
        "Callable[[int, int, int], object]",
        module.locking,  # ty: ignore[possibly-missing-attribute] - Windows-only API
    )


def list_names(directory: Path) -> tuple[str, ...]:
    """Return the live log names under ``directory``, sorted, one per identity.

    Archives are rotated history rather than log identities, and a directory
    that does not exist holds no names.
    """
    if not directory.is_dir():
        return ()
    names = {
        entry.name.removesuffix(".log")
        for entry in directory.iterdir()
        if _is_live(entry)
    }
    return tuple(sorted(names))


def archive_paths(directory: Path, name: str) -> tuple[Path, ...]:
    """Return ``name``'s archives, oldest first, as ``.1`` is the newest."""
    if not directory.is_dir():
        return ()
    found: list[tuple[int, str, Path]] = []
    for entry in directory.iterdir():
        sequence = _sequence_of(entry.name, name)
        if sequence is None:
            continue
        found.append((sequence, entry.name, entry))
    found.sort(key=lambda item: (-item[0], item[1]))
    return tuple(entry for _sequence, _name, entry in found)


def _is_live(entry: Path) -> bool:
    """Return whether ``entry`` is a live log file rather than history."""
    if not entry.name.endswith(".log") or entry.name.startswith("."):
        return False
    if not entry.is_file():
        return False
    return not is_archive_shaped(entry.name.removesuffix(".log"))


def _sequence_of(filename: str, name: str) -> int | None:
    """Return the archive number ``filename`` carries for ``name``, or ``None``.

    The archive segment after the dot must start with a digit and may carry
    anything else.
    """
    for suffix in (".log.gz", ".log"):
        if not filename.endswith(suffix):
            continue
        stem = filename.removesuffix(suffix)
        prefix = f"{name}."
        if not stem.startswith(prefix):
            return None
        tail = stem.removeprefix(prefix)
        digits = _SEQUENCE.match(tail)
        if digits is None:
            return None
        return int(digits.group())
    return None

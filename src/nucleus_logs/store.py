"""Log identities, their live files, and the archive namespace they share.

A live log is ``<name>.log``; rotation renames history to ``<name>.<N>.log``
and, when compression is on, ``<name>.<N>.log.gz``. A live name carrying a dot
followed by a digit would land in that history namespace, which is why
:func:`validate_name` refuses it.
"""

import re
from pathlib import Path

from nucleus_logs import console

"""Public API of this module."""
__all__ = (
    "archive_paths",
    "is_archive_shaped",
    "list_names",
    "live_path",
    "validate_name",
)

"""The characters a log name may carry, exactly as the shell's case pattern does."""
_ALLOWED = re.compile(r"[A-Za-z0-9._-]+")

"""The archive marker in a live name: a dot followed by a digit, anywhere."""
_ARCHIVE_MARKER = re.compile(r"\.[0-9]")

"""The leading digits of an archive's sequence number."""
_SEQUENCE = re.compile(r"[0-9]+")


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

    The shell matched ``<name>.[0-9]*.log`` and ``<name>.[0-9]*.log.gz``, so the
    segment after the dot must start with a digit and may carry anything else.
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

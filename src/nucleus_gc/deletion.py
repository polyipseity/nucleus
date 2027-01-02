"""Recoverable deletion through the repository's safe-delete transport.

Every removal goes through ``safe-rm`` and, where it is absent, ``rip``, so a
mistaken deletion stays recoverable. A host with neither is a provisioning
defect and refuses to delete rather than reaching for ``rm``.
"""

import os
import shutil
from collections.abc import Iterator, Sequence
from pathlib import Path

from nucleus.core import stream
from nucleus.core.deletion import DELETION_TRANSPORTS
from nucleus.core.identity import GC
from nucleus_gc import console, context

"""Public API of this module."""
__all__ = ("remove", "remove_entries")

"""The argv byte budget for one removal call, safely under every host's limit."""
_ARG_BUDGET = 16 * 1024


def remove(path: Path, *, recursive: bool = False) -> bool:
    """Move ``path`` to the recoverable graveyard, returning whether it left.

    The transport's output streams live under the ``gc`` label, so a failure
    keeps the transport's own reason before the caller's warning.
    """
    executable, name = _transport()
    argv = (executable, *_flags(name, recursive), "--", str(path))
    completed = context.child(
        argv,
        display=stream.Display.LIVE,
        label=GC.name,
        check=False,
    )
    return completed.ok


def remove_entries(paths: Sequence[Path]) -> tuple[int, tuple[Path, ...]]:
    """Remove top-level entries in bounded transport calls.

    Returns how many entries were confirmed removed and the entries that still
    exist. A transport child that exits nonzero confirms no removal for its
    chunk, so its entries stay unconfirmed even when they no longer exist, and a
    caller fails its step when the confirmed count falls short or any entry
    remains. Transport output streams live under the ``gc`` label.
    """
    entries = tuple(paths)
    if not entries:
        return (0, ())
    executable, name = _transport()
    flags = _flags(name, recursive=True)
    removed = 0
    for chunk in _chunks(executable, flags, entries):
        completed = context.child(
            (executable, *flags, "--", *(str(path) for path in chunk)),
            display=stream.Display.LIVE,
            label=GC.name,
            check=False,
        )
        if completed.returncode != 0:
            continue
        removed += sum(1 for path in chunk if not _present(path))
    remaining = tuple(path for path in entries if _present(path))
    return (removed, remaining)


def _present(path: Path) -> bool:
    """Return whether ``path`` still exists, counting dangling symlinks.

    WHY: ``Path.exists()`` follows symlinks, so a dangling symlink on its own
    reports absent even though the entry is still there.
    """
    return path.exists() or path.is_symlink()


def _chunks(
    executable: str, flags: tuple[str, ...], entries: Sequence[Path]
) -> Iterator[tuple[Path, ...]]:
    """Yield bounded groups of entries whose argument vector fits the budget."""
    base = _argv_bytes((executable, *flags, "--"))
    used = base
    chunk: list[Path] = []
    for entry in entries:
        size = _argv_bytes((str(entry),))
        if chunk and used + size > _ARG_BUDGET:
            yield tuple(chunk)
            chunk = []
            used = base
        chunk.append(entry)
        used += size
    if chunk:
        yield tuple(chunk)


def _argv_bytes(arguments: Sequence[str]) -> int:
    """Return the bytes the arguments take in a child's argument vector."""
    return sum(len(os.fsencode(argument)) + 1 for argument in arguments)


def _transport() -> tuple[str, str]:
    """Return the resolved deletion transport and its program name."""
    for name in DELETION_TRANSPORTS:
        executable = shutil.which(name)
        if executable is not None:
            return (executable, name)
    console.die(
        "no recoverable deletion tool is available, nucleus apply provisions "
        "safe-rm, and rip is its fallback"
    )


def _flags(name: str, recursive: bool) -> tuple[str, ...]:
    """Return the transport's force and recursion flags for ``name``.

    ``safe-rm`` is an ``rm`` clone and needs ``-r`` for a directory; ``rip``
    buries the named path as it stands and only needs its non-interactive flag.
    """
    if name == "rip":
        return ("-f",)
    if recursive:
        return ("-r", "-f")
    return ("-f",)

"""Recoverable deletion through the repository's safe-delete transport.

Every removal goes through ``safe-rm`` and, where it is absent, ``rip``, so a
mistaken deletion stays recoverable. A host with neither is a provisioning
defect and refuses to delete rather than reaching for ``rm``.
"""

import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus.core.deletion import DELETION_TRANSPORTS
from nucleus_gc import console

"""Public API of this module."""
__all__ = ("remove",)


def remove(path: Path, *, recursive: bool = False) -> bool:
    """Move ``path`` to the recoverable graveyard, returning whether it left.

    The transport's output streams live under the ``gc`` label, so a failure
    keeps the transport's own reason before the caller's warning.
    """
    executable, name = _transport()
    argv = (executable, *_flags(name, recursive), "--", str(path))
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="gc",
        check=False,
    )
    return completed.ok


def _transport() -> tuple[str, str]:
    """Return the resolved deletion transport and its program name."""
    for name in DELETION_TRANSPORTS:
        executable = shutil.which(name)
        if executable is not None:
            return (executable, name)
    console.die(
        "no recoverable deletion tool is available; nucleus apply provisions "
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

"""Recoverable deletion of VM artifacts through the repository's transports.

The shell entry point deleted with ``rm``. This command keeps the repository's
rule instead: every removal goes through ``safe-rm`` and, where it is absent,
``rip``, so a mistaken deletion stays recoverable. A host with neither is a
provisioning defect and refuses to delete rather than reaching for ``rm``.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process
from nucleus_vm import console

"""Public API of this module."""
__all__ = ("remove",)

"""The recoverable deletion transports, in the order ``lib.sh`` prefers them."""
_TRANSPORTS = ("safe-rm", "rip")


def remove(path: Path, *, recursive: bool = False) -> bool:
    """Move ``path`` to the recoverable graveyard, returning whether it left.

    A non-zero transport writes the transport's own stderr through, so the
    caller's warning keeps the reason, exactly as ``rm``'s line reached the
    terminal before.
    """
    executable, name = _transport()
    completed = process.run(
        (executable, *_flags(name, recursive), "--", str(path)), check=False
    )
    if not completed.ok:
        sys.stderr.write(completed.stderr)
        return False
    return True


def _transport() -> tuple[str, str]:
    """Return the resolved deletion transport and its program name."""
    for name in _TRANSPORTS:
        executable = shutil.which(name)
        if executable is not None:
            return (executable, name)
    console.error(
        "no recoverable deletion tool is available; nucleus-apply provisions "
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

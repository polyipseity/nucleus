"""Recoverable deletion through the repository's safe-delete transport.

The shell entry point deleted archives with ``rm`` and ``find -delete``. This
command keeps the repository's rule instead: every removal goes through
``safe-rm`` and, where it is absent, ``rip``, so a mistaken deletion stays
recoverable. A host with neither is a provisioning defect and refuses to delete
rather than reaching for ``rm``.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process
from nucleus_logs import console

"""Public API of this module."""
__all__ = ("remove",)

"""The recoverable deletion transports, in the order ``lib.sh`` prefers them."""
_TRANSPORTS = ("safe-rm", "rip")


def remove(path: Path) -> bool:
    """Move ``path`` to the recoverable graveyard, returning whether it left.

    A non-zero transport writes the transport's own stderr through, so the
    caller's warning keeps the reason, exactly as ``rm``'s line reached the
    terminal before.
    """
    executable, name = _transport()
    completed = process.run((executable, *_flags(name), "--", str(path)), check=False)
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


def _flags(name: str) -> tuple[str, ...]:
    """Return the force flag for ``name``; every removal here targets a file."""
    # WHY one tuple: safe-rm is an rm clone that takes -f, and rip's
    # non-interactive flag is also -f, so the two spellings coincide.
    return ("-f",)

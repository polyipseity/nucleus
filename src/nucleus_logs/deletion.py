"""Recoverable deletion through the repository's safe-delete transport.

Every removal goes through ``safe-rm`` and, where it is absent, ``rip``, so a
mistaken deletion stays recoverable. A host with neither is a provisioning
defect and refuses to delete rather than reaching for ``rm``.
"""

import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus.core.deletion import DELETION_TRANSPORTS
from nucleus_logs import console

"""The label every log command line carries."""
_LABEL = "logs"

"""Public API of this module."""
__all__ = ("remove",)


def remove(
    path: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> bool:
    """Move ``path`` to the recoverable graveyard, returning whether it left.

    A non-zero transport writes the transport's own stderr through, so the
    caller's warning keeps the reason.
    """
    executable, name = _transport()
    completed = stream.run(
        (executable, *_flags(name), "--", str(path)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.ok


def _transport() -> tuple[str, str]:
    """Return the resolved deletion transport and its program name."""
    for name in DELETION_TRANSPORTS:
        executable = shutil.which(name)
        if executable is not None:
            return (executable, name)
    console.error(
        "no recoverable deletion tool is available, nucleus apply provisions "
        "safe-rm, and rip is its fallback"
    )


def _flags(name: str) -> tuple[str, ...]:
    """Return the force flag for ``name``; every removal here targets a file."""
    # WHY one tuple: safe-rm is an rm clone that takes -f, and rip's
    # non-interactive flag is also -f, so the two spellings coincide.
    return ("-f",)

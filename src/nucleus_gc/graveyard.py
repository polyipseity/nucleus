"""Reporting the recoverable-deletion graveyard without touching it.

``nucleus gc graveyard`` answers "how much is sitting in the trash" and never
frees anything: the entries stay recoverable, and returning space is the
operator's decision.
"""

import os
from pathlib import Path

from nucleus.core import stream
from nucleus.core.identity import GC
from nucleus_gc import console, context

"""Public API of this module."""
__all__ = ("report",)

"""Where the graveyard lives under the USER root when ``RIP_GRAVEYARD`` is unset."""
_FALLBACK = Path("state") / "rip" / "graveyard"

"""The placeholder ``oldest`` carries when the graveyard is empty or absent."""
_NONE = "none"


def report() -> None:
    """Write the path, entry count, disk usage, and oldest entry."""
    path = Path(os.environ.get("RIP_GRAVEYARD") or context.user_root() / _FALLBACK)
    entries = 0
    total = 0
    oldest = _NONE
    oldest_mtime: int | None = None
    if path.is_dir():
        total = _kilobytes(path) * 1024
        for entry in path.iterdir():
            entries += 1
            mtime = int(entry.stat().st_mtime)
            if oldest_mtime is None or mtime < oldest_mtime:
                oldest_mtime = mtime
                oldest = str(entry)
    console.say(f"graveyard: {path}")
    console.say(f"entries: {entries}")
    console.say(f"bytes: {total}")
    console.say(f"oldest: {oldest}")


def _kilobytes(path: Path) -> int:
    """Return the disk usage ``du -sk`` reports for ``path``, in kibibytes."""
    completed = stream.run(
        ("du", "-sk", str(path)),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=GC.name,
        check=False,
    )
    if not completed.ok:
        console.error(f"du failed for the graveyard at '{path}'")
    field = completed.stdout.split(maxsplit=1)[0] if completed.stdout.strip() else ""
    if not field.isascii() or not field.isdigit():
        console.error(f"du reported no usage for the graveyard at '{path}'")
    return int(field)

"""Drop Spotlight exclusion markers into matching directories under ``~/dev``."""

import os
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-spotlight-exclusions"


def run(argv: Sequence[str]) -> int:
    """Create ``.metadata_never_index`` in every directory named by the caller."""
    raw = os.environ.get("SPOTLIGHT_EXCLUDED_DIR_NAMES") or (argv[0] if argv else "")
    names = set(raw.split())
    if not names:
        _support.fail(
            NAME,
            "usage: macos-configure-spotlight-exclusions '<name> [name ...]>'",
        )
    dev_root = _support.home() / "dev"
    emitted = _support.create_directory(dev_root, NAME, False)
    updated = 0
    for directory, _subdirectories, _files in os.walk(dev_root):
        if Path(directory).name not in names:
            continue
        marker = Path(directory) / ".metadata_never_index"
        if marker.is_file():
            continue
        emitted = _support.create_file(marker, NAME, emitted)
        updated += 1
    if updated > 0:
        _support.say(
            NAME, f"added Spotlight exclusion markers to {updated} dev directories."
        )
    return 0

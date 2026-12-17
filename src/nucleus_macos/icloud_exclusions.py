"""Mark matching iCloud directories with the FileProvider ignore xattr."""

import json
import os
import time
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("ATTRIBUTE", "NAME", "run")

"""The attribute FileProvider reads to keep a directory out of iCloud sync."""
ATTRIBUTE = "com.apple.fileprovider.ignore#P"

"""The activation step name."""
NAME = "macos-configure-icloud-exclusions"


def run(argv: Sequence[str]) -> int:
    """Apply the exclusion attribute under every configured managed root."""
    if len(argv) != 4:
        _support.fail(
            NAME,
            "usage: macos-configure-icloud-exclusions <jq> <find> "
            "<excluded-dirs-json> <managed-roots-json>",
        )
    names = _strings(argv[2])
    roots = _strings(argv[3])
    started = time.monotonic()
    count = 0
    for relative in roots:
        if not relative:
            continue
        root = _support.home() / relative
        if not root.is_dir():
            continue
        count += _apply(root, names)
    elapsed = int(time.monotonic() - started)
    if count > 0:
        _support.say(
            NAME, f"iCloud exclusion applied to {count} directories in {elapsed}s"
        )
    return 0


def _strings(document: str) -> list[str]:
    """Decode a JSON array of strings, failing loudly on any other shape."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(NAME, f"invalid JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(NAME, "expected a JSON array of strings")
    items: list[str] = []
    for item in decoded:
        if not isinstance(item, str):
            _support.fail(NAME, "expected a JSON array of strings")
        items.append(item)
    return items


def _apply(root: Path, names: list[str]) -> int:
    """Tag matching directories and stop descending into each tagged one."""
    if not names:
        return 0
    wanted = set(names)
    count = 0
    for directory, subdirectories, _files in os.walk(root):
        if Path(directory).name not in wanted:
            continue
        subdirectories.clear()
        completed = _support.run((_support.XATTR, "-w", ATTRIBUTE, "1", directory))
        if completed.returncode == 0:
            count += 1
    return count

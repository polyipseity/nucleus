"""Executable checks shared by the managed-package verbs."""

import os
from pathlib import Path

"""Public API of this module."""
__all__ = ("executable",)


def executable(path: str) -> bool:
    """Return whether ``path`` is an executable file.

    WHY the file test as well: a directory carries every execute bit, and a store
    path that names a directory would otherwise pass as a runnable binary.
    """
    return Path(path).is_file() and os.access(path, os.X_OK)

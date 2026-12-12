"""Probing store binaries and running the children whose output an operator reads."""

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import process, stream

"""Public API of this module."""
__all__ = ("executable", "streamed")


def executable(path: str) -> bool:
    """Return whether ``path`` is an executable file.

    WHY the file test as well: a directory carries every execute bit, and a store
    path that names a directory would otherwise pass as a runnable binary.
    """
    return Path(path).is_file() and os.access(path, os.X_OK)


def streamed(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    stdout: bool = True,
    stderr: bool = True,
) -> process.Completed:
    """Run ``argv`` and write the requested streams through to this process's own.

    WHY forwarding at all: the shell left every foreground child's streams
    inherited, so an install's progress and a failed install's diagnostics reached
    the activation log. A child captured and dropped would hide exactly the lines
    an operator reads.

    ``stdout`` and ``stderr`` name a stream the original redirected away instead,
    such as ``2>/dev/null`` on a cosmetic warning.
    """
    completed = process.run(argv, env=env, check=False)
    if stdout:
        stream.forward_text(sys.stdout, completed.stdout)
    if stderr:
        stream.forward_text(sys.stderr, completed.stderr)
    return completed

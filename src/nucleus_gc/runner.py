"""Running one child with both streams inherited, for delegations that stream.

:func:`nucleus.core.process.run` captures both streams, which is right for a
probe and wrong for a delegation whose output the operator watches. The
delegations here (the logs app, duperemove, the VM command, the macOS preference
purge) hand the terminal to the child unchanged.
"""

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

"""Public API of this module."""
__all__ = ("forward",)


def forward(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run ``argv`` with inherited streams and return its exit status."""
    completed = subprocess.run(tuple(argv), cwd=cwd, env=env, check=False)
    return completed.returncode

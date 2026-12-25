"""Hand off a ready bootstrap to the checkout's apply launcher.

This module runs ``scripts/apply.py`` with the current interpreter after the
bootstrap dependencies are ready. It forwards the apply arguments unchanged and
returns the child's exit status.
"""

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

"""Public API of this module."""
__all__ = ("run",)


def run(root: Path, apply_arguments: Sequence[str]) -> int:
    """Run ``scripts/apply.py`` with ``apply_arguments`` and return its exit status."""
    command = (sys.executable, str(root / "scripts" / "apply.py"), *apply_arguments)
    completed = subprocess.run(
        command,
        cwd=root,
        env=os.environ.copy(),
        check=False,
        shell=False,
    )
    return completed.returncode

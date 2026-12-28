"""Hand off a ready bootstrap to the checkout's apply launcher.

This module runs ``scripts/apply.py`` with the current interpreter after the
bootstrap dependencies are ready. It forwards the apply arguments unchanged and
returns the child's exit status.
"""

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import stream

"""Public API of this module."""
__all__ = ("run",)


def run(root: Path, apply_arguments: Sequence[str]) -> int:
    """Run ``scripts/apply.py`` with ``apply_arguments`` and return its exit status."""
    command = (sys.executable, str(root / "scripts" / "apply.py"), *apply_arguments)
    completed = stream.run(
        command,
        display=stream.Display.LIVE,
        label="bootstrap",
        shown_argv=("scripts/apply.py", *apply_arguments),
        cwd=root,
        env=os.environ.copy(),
        # WHY inherited console: interactive apply escalation prompts through the
        # controlling terminal, strict mode has already failed before handoff,
        # and internal activation stays noninteractive.
        stdio=stream.Stdio.INHERIT,
        check=False,
    )
    return completed.returncode

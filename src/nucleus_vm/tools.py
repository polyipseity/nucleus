"""The external tools a subcommand cannot run without.

``require_command`` in ``src/scripts/lib/lib.sh`` ended the run when a tool was
missing; the port keeps that hard failure instead of degrading to a silent skip.
"""

import shutil

from nucleus_vm import console

"""Public API of this module."""
__all__ = ("require", "which")


def require(name: str) -> None:
    """Abandon the run when ``name`` is not on ``PATH``.

    Raises:
        VmError: Always when the tool is absent, so callers never branch on a
            half-available tool.
    """
    if shutil.which(name) is None:
        console.error(f"{name} is required but was not found in PATH")


def which(name: str) -> bool:
    """Return whether ``name`` is on ``PATH``."""
    return shutil.which(name) is not None

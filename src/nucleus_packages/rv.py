"""``sync-rv``: the rv project's package lock, from either host's activation.

The logic lives in :mod:`nucleus.core.rv_packages` because the Windows apply and
both POSIX hosts answer the same question; this module is only the verb.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus.core import rv_packages as rv_owner
from nucleus_packages import console

"""Public API of this module."""
__all__ = ("run",)


def run(argv: Sequence[str]) -> int:
    """Sync the rv project below ``<repo-root>`` and return the step's status.

    Raises:
        console.PackagesError: When the project cannot be synced, because a
            host that declares the manifest but cannot sync it has a real gap.
    """
    if len(argv) != 1:
        console.error("usage: sync-rv <repo-root>", label="rv-packages", code=2)
    try:
        rv_owner.rv_packages(Path(argv[0]), enabled=True)
    except rv_owner.RvPackagesError as cause:
        # WHY reported: the owner already wrote the error line under its own
        # label, so main must not write it a second time.
        raise console.PackagesError(str(cause), reported=True) from cause
    return 0

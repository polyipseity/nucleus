"""``sync-rv``: the rv project's package lock, for Windows activation.

The verb exists because Windows pre-installs R libraries through rv; POSIX hosts
take R and its libraries from the Nix R wrapper, so their activation never calls
it. The logic lives in :mod:`nucleus.core.rv_packages`; this module is only the
verb.
"""

from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import rv_packages as rv_owner
from nucleus.core.cli import Parsed
from nucleus_packages import console

"""Public API of this module."""
__all__ = ("run",)


def run(parsed: Parsed) -> int:
    """Sync the live checkout's rv project and return the step's status.

    Positional contract: ``<repo-root>`` is the declared root, which the live
    resolution takes as its hint; activation passes the flake's store snapshot,
    so the step resolves the checkout itself.

    Raises:
        console.PackagesError: When the project cannot be synced, because a
            host that declares the manifest but cannot sync it has a real gap.
    """
    try:
        rv_owner.rv_packages_live(
            Path(core_cli.value(parsed, "repo-root")), enabled=True
        )
    except rv_owner.RvPackagesError as cause:
        # WHY reported: the owner already wrote the error line under its own
        # label, so main must not write it a second time.
        raise console.PackagesError(str(cause), reported=True) from cause
    return 0

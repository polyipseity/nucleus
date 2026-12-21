"""Converge GUI app auto-start to the ``apps.json`` registry on macOS.

WHY the registry CLI owns the mechanism: it converges every app to one
LaunchAgent after disabling the app-native startup, so no app-owned startup path
stays active. The registry is read from the live checkout, not from this
command's store snapshot, because a store tree carries no live checkout ``src/nucleus_integrations/apps.json``.
"""

from collections.abc import Sequence

from nucleus.core.repo import RepositoryError, repository_root
from nucleus_integrations import autostart
from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-app-autostart"

"""The label every line from this step carries."""
_LABEL = "autostart"


def run(argv: Sequence[str]) -> int:
    """Run the registry's ``apply`` action against the live checkout."""
    del argv
    try:
        root = repository_root()
    except RepositoryError as error:
        _support.fail(_LABEL, str(error))
    return autostart.run(("apply",), root=root)

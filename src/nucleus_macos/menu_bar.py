"""Converge per-app menu-bar and tray icon visibility on macOS.

WHY the shared owner holds the preference: macOS and NixOS read the same
``apps.json`` declaration, so one module writes it. Icon visibility is an AND of
the app-native setting and the OS, so the native setting is set, never disabled.

The registry is read from the live checkout, not from this command's store
snapshot, because a store tree carries no live checkout ``src/nucleus_integrations/apps.json``.
"""

from collections.abc import Sequence

from nucleus.core.repo import RepositoryError, repository_root
from nucleus_integrations import menu_bar
from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-menu-bar"

"""The label every line from this step carries."""
_LABEL = "menu-bar"


def run(argv: Sequence[str]) -> int:
    """Run the registry's ``apply`` action against the live checkout."""
    del argv
    try:
        root = repository_root()
    except RepositoryError as error:
        _support.fail(_LABEL, str(error))
    return menu_bar.run(("apply",), root=root)

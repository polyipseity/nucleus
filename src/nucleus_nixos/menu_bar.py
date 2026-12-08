"""Converge per-app menu-bar and tray icon visibility on NixOS.

WHY the shared owner holds the preference: macOS and NixOS read the same
``apps.json`` declaration, so one module writes it and the per-user dispatch
lives there too. Icon visibility is an AND of the app-native setting and the OS,
so the native setting is set, never disabled.
"""

from collections.abc import Sequence

from nucleus_integrations import menu_bar
from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "nixos-configure-menu-bar"


def run(argv: Sequence[str]) -> int:
    """Run the registry's ``apply`` action through the python owner."""
    del argv
    root = _support.repo_root()
    if root is None:
        _support.fail(
            NAME,
            "cannot resolve the nucleus repo root; run nucleus-apply before "
            "this activation step.",
        )
    if menu_bar.run(("apply",), root=root) != 0:
        _support.fail(NAME, "one or more app icons failed to converge.")
    return 0

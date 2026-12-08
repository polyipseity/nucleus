"""Converge GUI app auto-start to the ``apps.json`` registry on NixOS.

WHY the registry CLI owns the mechanism: it converges every app to one
XDG-autostart desktop entry per user after disabling the app-native startup, so
no app-owned startup path stays active.
"""

from collections.abc import Sequence

from nucleus_integrations import autostart
from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "nixos-configure-app-autostart"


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
    if autostart.run(("apply",), root=root) != 0:
        _support.fail(NAME, "one or more apps failed to converge.")
    return 0

"""Converge GUI app auto-start to the ``apps.json`` registry on NixOS.

WHY the registry CLI owns the mechanism: it converges every app to one
XDG-autostart desktop entry per user after disabling the app-native startup, so
no app-owned startup path stays active.
"""

from collections.abc import Sequence

from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "nixos-configure-app-autostart"


def run(argv: Sequence[str]) -> int:
    """Run the registry CLI's ``apply`` action through ``argv[0]``."""
    if not argv:
        _support.fail(NAME, f"usage: {NAME} <bash>")
    bash = _support.require_executable(NAME, argv[0])
    root = _support.repo_root()
    if root is None:
        _support.fail(
            NAME,
            "cannot resolve the nucleus repo root; run nucleus-apply before "
            "this activation step.",
        )
    cli = root / "src/scripts/autostart.sh"
    if not cli.is_file():
        _support.warn(
            NAME,
            f"registry CLI not found at {cli}; skipping app auto-start convergence.",
        )
        return 0
    completed = _support.run((bash, str(cli), "apply"), _support.repo_environment(root))
    if completed.returncode != 0:
        _support.fail(NAME, "one or more apps failed to converge.")
    return 0

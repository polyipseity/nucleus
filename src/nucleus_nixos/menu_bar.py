"""Converge per-app menu-bar and tray icon visibility on NixOS.

WHY the registry CLI owns the preference: this mirrors the macOS icon
convergence, so each app declares its desired icon state in ``apps.json`` and
the CLI dispatches to every real user. Icon visibility is an AND of the
app-native setting and the OS, so the native setting is set, never disabled.
"""

from collections.abc import Sequence

from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "nixos-configure-menu-bar"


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
    cli = root / "src/scripts/menu-bar.sh"
    if not cli.is_file():
        _support.warn(
            NAME,
            f"registry CLI not found at {cli}; skipping menu-bar icon convergence.",
        )
        return 0
    completed = _support.run((bash, str(cli), "apply"), _support.repo_environment(root))
    if completed.returncode != 0:
        _support.fail(NAME, "one or more app icons failed to converge.")
    return 0

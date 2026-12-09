"""Hide the default macOS menu bar items and tighten status-item spacing.

macOS 27 caveat: Apple rewrote the menu bar, so its own system icons (Wi-Fi,
Control Centre, clock) ignore NSStatusItemSpacing and only third-party status
items tighten. A full logout may be required for the spacing writes to take
effect; killing ControlCentre is not always enough.

WHY this runs in activation rather than as ``CustomUserPreferences``: ByHost
(``-currentHost``) domains cannot be written that way, and the per-user domains
need console-user context.
"""

from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-menu-bar"

"""The label every line from this step carries."""
_LABEL = "menu-bar"

"""The default items to hide, in convergence order, with the failure to report.

Every entry is written as the console user: the Spotlight variant is ByHost,
Battery is hidden in its own domain (12, everywhere), the status item is a
per-user key, and the two spacing keys are ByHost.

WHY the separate status-item write: the Control Centre battery item and its
status item are independent keys, so hiding one leaves the icon visible.
"""
_WRITES = (
    (
        (
            "-currentHost",
            "write",
            "com.apple.Spotlight",
            "MenuItemHidden",
            "-bool",
            "true",
        ),
        "failed to hide Spotlight menu bar icon.",
    ),
    (
        ("-currentHost", "write", "com.apple.controlcenter", "Battery", "-int", "12"),
        "failed to hide Control Centre battery item.",
    ),
    (
        (
            "write",
            "com.apple.controlcenter",
            "NSStatusItem Visible Battery",
            "-bool",
            "false",
        ),
        "failed to hide Control Centre battery status item.",
    ),
    # Spacing at the documented floor of 0; 4 is the manual fallback if icons
    # overlap after this takes effect. These values only tighten third-party
    # items on macOS 27 (see the module docstring).
    (
        (
            "-currentHost",
            "write",
            "-globalDomain",
            "NSStatusItemSpacing",
            "-int",
            "0",
        ),
        "failed to set NSStatusItemSpacing.",
    ),
    (
        (
            "-currentHost",
            "write",
            "-globalDomain",
            "NSStatusItemSelectionPadding",
            "-int",
            "0",
        ),
        "failed to set NSStatusItemSelectionPadding.",
    ),
)


def run(argv: Sequence[str]) -> int:
    """Hide the items in the console session, then restart Control Centre.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    _support.say(_LABEL, "hiding default menu bar items...")
    user = _support.console_user()
    if user is None:
        _support.say(_LABEL, "skipped (no GUI session).")
    else:
        for defaults_args, failure in _WRITES:
            completed = _support.run(
                _support.asuser(user, (_support.DEFAULTS, *defaults_args))
            )
            if completed.returncode != 0:
                _support.fail(_LABEL, failure)
        # Restart Control Centre so the writes apply immediately. killall exits 1
        # when it is not running, and the defaults still apply at next launch. On
        # macOS 27 this may not move the spacing at all; a full logout is the
        # fallback (see the module docstring).
        # WHY the failure is ignored: Control Centre may not be running, so its
        # absence is not a convergence failure.
        _support.run(_support.asuser(user, (_support.KILLALL, "ControlCenter")))
    _support.say(_LABEL, "done")
    return 0

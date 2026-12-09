"""Force Mission Control to span desktops across displays.

The write targets the logged-in console user. Running it from system activation
re-asserts the preference after migrations and major macOS updates, which
sometimes reset the ``com.apple.spaces`` user defaults.
"""

from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-configure-mission-control"

"""The label every line from this step carries."""
_LABEL = "power"

"""The preference that makes one set of desktops span every display."""
_WRITE = (
    _support.DEFAULTS,
    "write",
    "com.apple.spaces",
    "spans-displays",
    "-bool",
    "true",
)


def run(argv: Sequence[str]) -> int:
    """Enable ``spans-displays`` for the console session.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _support.console_user()
    if user is None:
        _support.say(_LABEL, "no active non-root console user; skipping write.")
        return 0
    # WHY no sudo -u hop: this domain belongs to the session, not to the user's
    # home, so entering the session is enough and root's write lands where the
    # console user reads it.
    completed = _support.run(_support.asuser(user, _WRITE, switch_user=False))
    if completed.returncode != 0:
        _support.fail(
            _LABEL,
            f"failed to enable Mission Control spans-displays for console uid "
            f"{user.uid}.",
        )
    return 0

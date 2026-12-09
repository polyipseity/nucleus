"""Refresh the Services menu caches after a bundle or workflow changes.

A new Automator workflow or ``.app`` appears in the Services menu only after
LaunchServices and the pasteboard server re-read their caches, and a bundle
removed from the store keeps being served from them until they do. ``pbs -update``
rewrites the cache the menus are built from; killing it alone only makes it
re-read what it already had.

The rescan runs in the console user's session, because ``pbs`` keeps per-user
caches: as root it would refresh root's Services instead.
"""

import time
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "refresh", "rescan", "run")

"""The activation step name."""
NAME = "macos-refresh-services-menu"

"""The LaunchServices registration tool, which owns the Services database."""
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks"
    "/LaunchServices.framework/Versions/A/Support/lsregister"
)

"""The pasteboard server that caches ``NSServicesStatus``."""
PBS = "/System/Library/CoreServices/pbs"

"""How long the caches need before the menu reflects them."""
SETTLE_SECONDS = 1


def run(argv: Sequence[str]) -> int:
    """Refresh the caches, then rescan ``pbs`` as the console user."""
    if len(argv) != 3:
        _support.fail(
            NAME, "usage: macos-refresh-services-menu <pbs> <launchctl> <sudo>"
        )
    pbs, launchctl, sudo = argv
    refresh()
    console_user = _console_user()
    if console_user is None:
        _support.warn(
            NAME,
            "no console user session (headless/SSH); Services rescan skipped",
        )
        return 0
    uid, user = console_user
    if not rescan(pbs, launchctl, sudo, uid, user):
        _support.warn(
            NAME,
            "pbs rescan failed; the Services menu may stay stale until the next login",
        )
    return 0


def refresh() -> None:
    """Flush the caches the Services menu is built from."""
    # WHY pbs is killed before lsregister: it caches the enabled state the deploy
    # steps just wrote, and the rescan publishes what lsregister rebuilt.
    _support.run((_support.KILLALL, "-KILL", "cfprefsd"))
    _support.run((LSREGISTER, "-kill", "-domain", "user"))
    _support.run((_support.KILLALL, "-KILL", "pbs"))
    time.sleep(SETTLE_SECONDS)
    _support.run((_support.KILLALL, "Finder"))


def rescan(pbs: str, launchctl: str, sudo: str, uid: str, user: str) -> bool:
    """Run ``pbs -update`` in the console user's session.

    ``pbs`` with no argument prints usage and exits 1, so ``-update`` is the only
    form that rescans.
    """
    completed = _support.run(
        (launchctl, "asuser", uid, sudo, "-H", "-u", user, pbs, "-update")
    )
    return completed.returncode == 0


def _console_user() -> tuple[str, str] | None:
    """Return the console session's uid and name, or ``None`` when it is headless."""
    try:
        completed = _support.run(("/usr/bin/stat", "-f%u", "/dev/console"))
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    uid = completed.stdout.strip()
    if not uid or uid == "0":
        return None
    try:
        named = _support.run(("/usr/bin/id", "-un", uid))
    except OSError:
        return None
    if named.returncode != 0 or not named.stdout.strip():
        return None
    return uid, named.stdout.strip()

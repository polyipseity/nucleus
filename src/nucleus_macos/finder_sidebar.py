"""Reconcile Finder sidebar favorites through ``mysides``."""

import json
import os
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = (
    "NAME",
    "favorite_names",
    "favorites",
    "reconcile_best_effort",
    "refresh_desktop_services",
    "run",
)

"""The activation step name."""
NAME = "macos-configure-finder-sidebar"

"""The default Finder entries that reappear after a daemon restart."""
_DEFAULT_EXTRAS = ("/", ".Trash")


def run(argv: Sequence[str]) -> int:
    """Ensure directories, reconcile favorites strictly, then verify the order."""
    if len(argv) != 5:
        _support.fail(
            NAME,
            "usage: macos-configure-finder-sidebar "
            "<favorites-json> <jq> <mysides> <expected-order> <managed-count>",
        )
    document, mysides, expected_order, managed_count = (
        argv[0],
        argv[2],
        argv[3],
        argv[4],
    )
    if not _executable(mysides):
        _support.warn(
            NAME,
            "mysides is unavailable; Finder favorites were not updated automatically.",
        )
        return 0
    entries = favorites(document)
    names = [entry["name"] for entry in entries]
    failed = False
    _ensure_directories(names)
    failed |= not _reconcile_strict(entries, mysides)
    listing = _list(mysides)
    actual = "|".join(_listed_names(listing)[: int(managed_count)])
    if actual != expected_order:
        _support.warn(
            NAME,
            f"mysides reported sidebar order mismatch "
            f"(expected: {expected_order}, actual: {actual}).",
        )
        failed = True
    _support.run((_support.KILLALL, "sharedfilelistd"))
    _support.run((_support.KILLALL, "-KILL", "cfprefsd"))
    if failed:
        _support.fail(
            NAME,
            "Finder favorites were partially updated; if stale entries persist, "
            "log out and log back in once.",
        )
    _support.say(NAME, "Finder favorites updated automatically.")
    return 0


def favorites(document: str) -> list[dict[str, str]]:
    """Decode the managed favorites array into ``name``/``url`` pairs."""
    try:
        decoded = json.loads(document)
    except json.JSONDecodeError as cause:
        _support.fail(NAME, f"invalid JSON: {cause}")
    if not isinstance(decoded, list):
        _support.fail(NAME, "expected a JSON array of favorites")
    entries: list[dict[str, str]] = []
    for entry in decoded:
        if not isinstance(entry, dict):
            _support.fail(NAME, "each favorite must be an object")
        name = entry.get("name")
        url = entry.get("url")
        if not isinstance(name, str) or not isinstance(url, str):
            _support.fail(NAME, "each favorite needs a name and a url")
        entries.append({"name": name, "url": url})
    return entries


def favorite_names(entries: Sequence[dict[str, str]]) -> list[str]:
    """Return the display names of ``entries`` in order."""
    return [entry["name"] for entry in entries]


def reconcile_best_effort(entries: Sequence[dict[str, str]], mysides: str) -> None:
    """Reconcile after the desktop restart, ignoring individual add failures."""
    names = favorite_names(entries)
    _pre_remove(names, mysides)
    _clear_all(mysides)
    for entry in entries:
        _support.run((mysides, "add", entry["name"], entry["url"]))
    _remove_default_extras(mysides)


def refresh_desktop_services() -> None:
    """Restart Finder and the menu-bar processes without ending the session."""
    uid = _support.run(("/usr/bin/id", "-u")).stdout.strip()
    _support.run(("/bin/launchctl", "kickstart", "-k", f"gui/{uid}/com.apple.Finder"))
    for process in ("SystemUIServer", "WindowManager"):
        _support.run((_support.KILLALL, process))


def _reconcile_strict(entries: Sequence[dict[str, str]], mysides: str) -> bool:
    """Replace the sidebar and return whether every managed add succeeded."""
    _pre_remove(favorite_names(entries), mysides)
    _clear_all(mysides)
    failed = False
    for entry in entries:
        completed = _support.run((mysides, "add", entry["name"], entry["url"]))
        if completed.returncode != 0:
            _support.warn(
                NAME,
                f"failed to add Finder favorite '{entry['name']}' ({entry['url']}).",
            )
            failed = True
    _remove_default_extras(mysides)
    return not failed


def _ensure_directories(names: Sequence[str]) -> None:
    """Create each favorite's directory, unconditionally for the system names."""
    system_names = {
        "Applications",
        "Desktop",
        "Documents",
        "Downloads",
        "Movies",
        "Music",
        "Pictures",
    }
    for name in names:
        path = _support.home() / name
        if name in system_names:
            path.mkdir(parents=True, exist_ok=True)
        elif not path.is_dir() and not path.is_symlink():
            path.mkdir(parents=True, exist_ok=True)


def _pre_remove(names: Sequence[str], mysides: str) -> None:
    """Remove managed names plus the defaults that a daemon restart recreates."""
    for name in names:
        _support.run((mysides, "remove", name))
    _remove_default_extras(mysides)


def _remove_default_extras(mysides: str) -> None:
    """Remove the root, user-home, and trash entries Finder always restores."""
    for name in (*_DEFAULT_EXTRAS, _user_name()):
        _support.run((mysides, "remove", name))


def _clear_all(mysides: str) -> None:
    """Remove every favorite currently listed."""
    for name in _listed_names(_list(mysides)):
        if name:
            _support.run((mysides, "remove", name))


def _list(mysides: str) -> str:
    """Return ``mysides list`` output, or an empty string when the probe fails."""
    completed = _support.run((mysides, "list"))
    if completed.returncode != 0:
        return ""
    return completed.stdout


def _listed_names(listing: str) -> list[str]:
    """Return the favorite name from each ``<name> -> <url>`` line."""
    return [line.split(" -> ", 1)[0] for line in listing.splitlines()]


def _user_name() -> str:
    """Return the invoking user's login name, as ``id -un`` does."""
    return _support.run(("/usr/bin/id", "-un")).stdout.strip()


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return Path(path).is_file() and os.access(path, os.X_OK)

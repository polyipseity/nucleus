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
    count = _managed_count(managed_count)
    if not _executable(mysides):
        _support.warn(
            NAME,
            "mysides is unavailable; Finder favorites were not updated automatically.",
        )
        return 0
    entries = favorites(document)
    names = favorite_names(entries)
    failed = False
    _ensure_directories(names)
    failed |= not _reconcile_strict(entries, mysides)
    listing = _list(mysides)
    actual = "|".join(_listed_names(listing)[:count])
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
    _remove_default_extras(mysides, names)


def refresh_desktop_services() -> None:
    """Restart Finder and the menu-bar processes without ending the session."""
    uid = _id("-u")
    _support.run(("/bin/launchctl", "kickstart", "-k", f"gui/{uid}/com.apple.Finder"))
    for process in ("SystemUIServer", "WindowManager"):
        _support.run((_support.KILLALL, process))


def _reconcile_strict(entries: Sequence[dict[str, str]], mysides: str) -> bool:
    """Replace the sidebar and return whether every managed add succeeded."""
    names = favorite_names(entries)
    _pre_remove(names, mysides)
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
    _remove_default_extras(mysides, names)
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
    emitted = False
    for name in names:
        path = _support.home() / name
        if name in system_names:
            emitted = _support.create_directory(path, NAME, emitted)
        elif not path.is_dir() and not path.is_symlink():
            # WHY: exist_ok tolerates an existing directory but not a dangling
            # symlink, and the managed tree may link a favorite before its
            # target exists, so the link is left in place instead of failing.
            emitted = _support.create_directory(path, NAME, emitted)


def _pre_remove(names: Sequence[str], mysides: str) -> None:
    """Remove managed names plus the defaults that a daemon restart recreates."""
    for name in names:
        _support.run((mysides, "remove", name))
    _remove_default_extras(mysides, names)


def _remove_default_extras(mysides: str, managed: Sequence[str]) -> None:
    """Remove the root, user-home, and trash entries Finder always restores.

    A managed favorite carrying one of those names is kept: the login user's
    name is also a legal favorite name, and removing it would delete a
    favorite this run just added.
    """
    for name in (*_DEFAULT_EXTRAS, _user_name()):
        if name not in managed:
            _support.run((mysides, "remove", name))


def _clear_all(mysides: str) -> None:
    """Remove every favorite currently listed."""
    for name in _listed_names(_list(mysides)):
        if name:
            _support.run((mysides, "remove", name))


def _list(mysides: str) -> str:
    """Return ``mysides list`` output, reporting a failed probe as a warning."""
    completed = _support.run((mysides, "list"))
    if completed.returncode == 0:
        return completed.stdout
    detail = completed.stderr.strip()
    reason = f": {detail}" if detail else ""
    _support.warn(
        NAME,
        f"mysides list failed (exit {completed.returncode}{reason}); "
        "the current sidebar could not be read.",
    )
    return ""


def _listed_names(listing: str) -> list[str]:
    """Return the favorite name from each ``<name> -> <url>`` line."""
    return [line.split(" -> ", 1)[0] for line in listing.splitlines()]


def _managed_count(value: str) -> int:
    """Return the parsed favorite count, failing on anything not a whole number."""
    try:
        count = int(value)
    except ValueError:
        _support.fail(NAME, f"managed-count must be a whole number, not '{value}'.")
    if count < 0:
        _support.fail(NAME, f"managed-count must not be negative (got {count}).")
    return count


def _user_name() -> str:
    """Return the invoking user's login name, as ``id -un`` does."""
    return _id("-un")


def _id(flag: str) -> str:
    """Return the trimmed ``/usr/bin/id <flag>`` output, failing on a bad result."""
    completed = _support.run(("/usr/bin/id", flag))
    value = completed.stdout.strip()
    if completed.returncode == 0 and value:
        return value
    detail = completed.stderr.strip()
    reason = f": {detail}" if detail else ""
    _support.fail(
        NAME,
        f"/usr/bin/id {flag} produced no value (exit {completed.returncode}){reason}.",
    )


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return Path(path).is_file() and os.access(path, os.X_OK)

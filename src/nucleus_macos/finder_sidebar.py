"""Reconcile Finder sidebar favorites through ``mysides``."""

import json
import os
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import process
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
            "mysides is unavailable, Finder favorites were not updated automatically",
        )
        return 0
    entries = favorites(document)
    names = favorite_names(entries)
    _ensure_directories(names)
    failed, resulting = _reconcile(entries, mysides, strict=True)
    actual = "|".join(resulting[:count])
    if actual != expected_order:
        _support.warn(
            NAME,
            f"mysides reported sidebar order mismatch, "
            f"expected {expected_order}, actual {actual}",
        )
        failed = True
    _support.run((_support.KILLALL, "sharedfilelistd"))
    _support.run((_support.KILLALL, "-KILL", "cfprefsd"))
    if failed:
        _support.fail(
            NAME,
            "Finder favorites were partially updated, if stale entries persist, "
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
    """Reconcile after the desktop restart, ignoring individual change failures."""
    _reconcile(entries, mysides, strict=False)


def refresh_desktop_services() -> None:
    """Restart Finder and the menu-bar processes without ending the session."""
    uid = _id("-u")
    _support.run(("/bin/launchctl", "kickstart", "-k", f"gui/{uid}/com.apple.Finder"))
    for process_name in ("SystemUIServer", "WindowManager"):
        _support.run((_support.KILLALL, process_name))


def _reconcile(
    entries: Sequence[dict[str, str]], mysides: str, *, strict: bool
) -> tuple[bool, list[str]]:
    """Apply only changed removes and adds and return the failure flag and resulting names."""
    desired = [(entry["name"], entry["url"]) for entry in entries]
    desired_urls = {name: _normalized_url(url) for name, url in desired}
    listed, current = _read_listing(mysides)
    matched_indices: list[int] = []
    matched_names: list[str] = []
    for index, (name, url) in enumerate(current):
        if name in desired_urls and desired_urls[name] == _normalized_url(url):
            matched_indices.append(index)
            matched_names.append(name)
    kept = 0
    for name, (wanted, _url) in zip(matched_names, desired, strict=False):
        if name != wanted:
            break
        kept += 1
    kept_indices = set(matched_indices[:kept])
    failed = not listed
    for index, (name, _url) in enumerate(current):
        if index in kept_indices:
            continue
        completed = _support.capture((mysides, "remove", name), label=NAME)
        if completed.returncode != 0 and strict:
            _support.warn(
                NAME,
                f"failed to remove Finder favorite '{name}'{_detail(completed)}",
            )
            failed = True
    added: list[str] = []
    for name, url in desired[kept:]:
        completed = _support.capture((mysides, "add", name, url), label=NAME)
        if completed.returncode == 0:
            added.append(name)
        elif strict:
            _support.warn(
                NAME,
                f"failed to add Finder favorite '{name}', {url}{_detail(completed)}",
            )
            failed = True
    resulting = [name for name, _url in desired[:kept]] + added
    return failed, resulting


def _read_listing(mysides: str) -> tuple[bool, list[tuple[str, str]]]:
    """Return whether the listing succeeded and the parsed favorites."""
    completed = _support.capture((mysides, "list"), label=NAME)
    if completed.returncode == 0:
        return True, _parse_listing(completed.stdout)
    detail = completed.stderr.strip()
    reason = f": {detail}" if detail else ""
    _support.warn(
        NAME,
        f"mysides list failed, exit {completed.returncode}{reason}, "
        "the current sidebar could not be read",
    )
    return False, []


def _parse_listing(listing: str) -> list[tuple[str, str]]:
    """Return each name and URL pair from a ``mysides list`` dump."""
    entries: list[tuple[str, str]] = []
    for line in listing.splitlines():
        name, separator, url = line.partition(" -> ")
        if separator and name:
            entries.append((name, url))
    return entries


def _normalized_url(url: str) -> str:
    """Return ``url`` without trailing slashes for comparison."""
    return url.rstrip("/")


def _detail(completed: process.Completed) -> str:
    """Return the child stderr as a suffix when it is non-empty."""
    stderr = completed.stderr.strip()
    return f": {stderr}" if stderr else ""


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


def _managed_count(value: str) -> int:
    """Return the parsed favorite count, failing on anything not a whole number."""
    try:
        count = int(value)
    except ValueError:
        _support.fail(NAME, f"managed-count must be a whole number, not '{value}'.")
    if count < 0:
        _support.fail(NAME, f"managed-count must not be negative, got {count}.")
    return count


def _id(flag: str) -> str:
    """Return the trimmed ``/usr/bin/id <flag>`` output, failing on a bad result."""
    completed = _support.capture(("/usr/bin/id", flag), label=NAME)
    value = completed.stdout.strip()
    if completed.returncode == 0 and value:
        return value
    detail = completed.stderr.strip()
    reason = f": {detail}" if detail else ""
    _support.fail(
        NAME,
        f"/usr/bin/id {flag} produced no value, exit {completed.returncode}{reason}.",
    )


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return Path(path).is_file() and os.access(path, os.X_OK)

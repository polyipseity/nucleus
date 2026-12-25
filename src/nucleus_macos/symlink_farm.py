"""Manage the ``/usr/local/bin`` symlinks for nixpkgs tools.

Positional arguments: the space-separated ``target->name`` pairs to install, then
an optional verbose log path. The farm directory comes from the environment,
which a test points at a temporary directory; production never sets it.

The GC sweep removes only symlinks into the store that are not in the current
farm. The create loop does replace a regular file occupying a managed link name,
because a stale file there would block the symlink. The marker file is skipped
during the sweep.

WHY the counts are what they are: the summary reports the farm's state, not the
number of writes, so a converged farm reports every link as active. A link whose
text matches but whose target is gone is reported as dangling, because a dead
mapping is a mapping bug rather than a converged farm.
"""

import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = (
    "DEFAULT_FARM_DIR",
    "DEFAULT_LOG_DIR",
    "FARM_DIR_ENV",
    "LOG_DIR_ENV",
    "MARKER",
    "NAME",
    "run",
)

"""The activation step name."""
NAME = "macos-symlink-farm"

"""The label every line from this step carries."""
_LABEL = "symlink-farm"

"""Where the GUI-visible tool links live by default."""
DEFAULT_FARM_DIR = Path("/usr/local/bin")

"""The marker file the sweep never removes."""
MARKER = ".nucleus-symlink-farm"

"""The environment variable that relocates the farm, for tests only."""
FARM_DIR_ENV = "NUCLEUS_FARM_DIR"

"""Where the verbose log lives by default."""
DEFAULT_LOG_DIR = Path("/Library/Application Support/nucleus/logs")

"""The environment variable that relocates the default log directory."""
LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The environment variable that echoes each write to stdout."""
VERBOSE_ENV = "NUCLEUS_VERBOSE"

"""The store prefix the GC sweep is allowed to reap."""
_STORE_PREFIX = "/nix/store/"

"""The separator between a mapping's target and its link name."""
_SEPARATOR = "->"


def run(argv: Sequence[str]) -> int:
    """Converge the farm to ``argv[0]``, then sweep what it no longer names."""
    if not 1 <= len(argv) <= 2:
        _support.fail(
            _LABEL,
            "usage: nucleus apply internal macos symlink_farm '<target->name> ...' [log]",
        )
    entries = _parse(argv[0])
    log_file = Path(argv[1]) if len(argv) > 1 else _default_log()
    _support.create_directory(log_file.parent, _LABEL, False)
    farm = Path(os.environ.get(FARM_DIR_ENV) or DEFAULT_FARM_DIR)
    _support.create_directory(farm, _LABEL, False)
    active, broken = _converge(entries, farm, log_file)
    collected = _sweep(entries, farm, log_file)
    _support.say(
        _LABEL,
        f"{active} active symlinks, {collected} GC'd, {broken} dangling "
        f"(log: {log_file})",
    )
    return 0


def _parse(text: str) -> list[tuple[str, str]]:
    """Split the argument into ``(target, name)`` pairs.

    WHY a malformed pair fails: without the separator check the whole word would
    become the link name, converging a nonsense path instead of reporting the
    mapping bug.
    """
    entries: list[tuple[str, str]] = []
    for word in text.split():
        target, separator, name = word.partition(_SEPARATOR)
        if not separator or not target or not name:
            _support.fail(
                _LABEL, f"malformed farm entry {word!r}, expected target->name"
            )
        entries.append((target, name))
    return entries


def _converge(
    entries: Sequence[tuple[str, str]], farm: Path, log_file: Path
) -> tuple[int, int]:
    """Install every mapping and return the active and dangling counts."""
    active = 0
    broken = 0
    for target, name in entries:
        link = farm / name
        if link.is_symlink() and os.readlink(link) == target:
            # WHY: the store path behind a matching link can be gone after a GC, so
            # resolve it. A dangling shim is a mapping bug, not a converged farm.
            if link.exists():
                active += 1
            else:
                broken += 1
                _support.warn(
                    _LABEL,
                    f"{name} → {target} does not exist; the mapping in "
                    "apple-sdk-tools.nix points at a missing store path",
                )
            continue
        _remove(link)
        try:
            link.symlink_to(target)
        except OSError as cause:
            _support.fail(_LABEL, f"failed to link {name} → {target} ({cause})")
        message = f"{name} → {target}"
        _log(log_file, message)
        _support.say(_LABEL, message)
        active += 1
    return active, broken


def _sweep(entries: Sequence[tuple[str, str]], farm: Path, log_file: Path) -> int:
    """Remove store links the farm no longer names, and return how many went."""
    managed = {name for _target, name in entries}
    collected = 0
    for link in sorted(farm.iterdir()):
        if link.name == MARKER or not link.is_symlink():
            continue
        target = os.readlink(link)
        if not target.startswith(_STORE_PREFIX) or link.name in managed:
            continue
        _remove(link)
        message = f"GC removed {link.name} → {target}"
        _log(log_file, message)
        _support.say(_LABEL, message)
        collected += 1
    return collected


def _remove(link: Path) -> None:
    """Remove whatever occupies a farm name, tolerating an absent path."""
    if not link.is_symlink() and not link.exists():
        return
    try:
        link.unlink()
    except OSError as cause:
        _support.fail(_LABEL, f"failed to remove {link} ({cause})")


def _default_log() -> Path:
    """Return the log path used when the caller names none."""
    override = os.environ.get(LOG_DIR_ENV)
    return (Path(override) if bool(override) else DEFAULT_LOG_DIR) / "symlink-farm.log"


def _log(log_file: Path, message: str) -> None:
    """Append one timestamped line, echoing it when verbose."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(f"[{stamp}] {_LABEL}: {message}\n")
    if bool(os.environ.get(VERBOSE_ENV)):
        _support.say(_LABEL, message)

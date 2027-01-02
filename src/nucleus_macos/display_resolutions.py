"""Match every external display's resolution to the built-in screen.

The mode strings come from ``displayplacer list``. Applying a mode needs a live
WindowServer session, so a headless activation warns and the next activation
with a GUI session re-applies; a failed apply never aborts the activation.

The BetterDisplay virtual screen reports itself as an ordinary external display,
so it is excluded by identity. ``configure_headless_display`` owns its size.
"""

import os
import re
import time
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-display-resolutions"

"""The label every line from this step carries."""
_LABEL = "display"

"""The display configuration tool."""
DISPLAYPLACER = "/opt/homebrew/bin/displayplacer"

"""The virtual screen's persistent identifier, checked before recreate."""
VIRTUAL_DISPLAY_PERSISTENT_ID = "4A560A93-4311-4F80-A757-F69D8BE2A082"

"""The virtual screen's serial identifier, which survives a recreate."""
VIRTUAL_DISPLAY_SERIAL_ID = "s2865085837"

"""The line prefix that starts a display block."""
_ID_PREFIX = "Persistent screen id:"

"""The line that names the built-in screen."""
_BUILT_IN = "Type: MacBook built in screen"

"""The current-mode marker a mode line carries."""
_CURRENT = "<-- current mode"


def run(argv: Sequence[str]) -> int:
    """Match every non-virtual external display to the primary's current mode.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    if not _executable(DISPLAYPLACER):
        return 0
    listing = _list_displays()
    if listing is None:
        _support.fail(_LABEL, "failed to list displays with displayplacer.")
    primary = _primary_id(listing)
    if primary is None:
        return 0
    mode4 = _mode(listing, primary, 4)
    if mode4 is None:
        mode4 = _current_mode(listing, primary)
    if mode4 is not None and not _mode_is_current(listing, primary, 4):
        if not _apply(primary, mode4):
            _support.warn(
                _LABEL, "failed to apply primary display mode with displayplacer."
            )
        time.sleep(1)
        listing = _list_displays()
        if listing is None:
            _support.fail(_LABEL, "failed to list displays with displayplacer.")
    target = _current_mode(listing, primary)
    target_width, target_height = _target_size(target)
    hidpi = target is not None and "scaling:on" in target
    for display_id in _ids(listing):
        if display_id == primary:
            continue
        block = _display_block(listing, display_id)
        if display_id == VIRTUAL_DISPLAY_PERSISTENT_ID or any(
            VIRTUAL_DISPLAY_SERIAL_ID in line for line in block
        ):
            continue
        modes = _modes(block)
        if hidpi:
            modes = [mode for mode in modes if "scaling:on" in mode]
        best = _best_mode(modes, target_width, target_height)
        if best is not None and not _apply(display_id, best):
            _support.warn(
                _LABEL, f"failed to apply mode {best!r} to display id {display_id}."
            )
    return 0


def _executable(path: str) -> bool:
    """Return whether ``path`` is an executable file."""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _list_displays() -> list[str] | None:
    """Return ``displayplacer list`` output, or ``None`` when it fails."""
    completed = _support.capture((DISPLAYPLACER, "list"), label=_LABEL)
    if completed.returncode != 0:
        return None
    return completed.stdout.splitlines()


def _ids(lines: Sequence[str]) -> list[str]:
    """Return every persistent display identifier in listing order."""
    return [
        line.split()[3]
        for line in lines
        if line.startswith(_ID_PREFIX) and len(line.split()) >= 4
    ]


def _primary_id(lines: Sequence[str]) -> str | None:
    """Return the built-in screen's identifier, else the first listed one."""
    last: str | None = None
    for line in lines:
        if line.startswith(_ID_PREFIX):
            fields = line.split()
            if len(fields) >= 4:
                last = fields[3]
        elif _BUILT_IN in line and last is not None:
            return last
    ids = _ids(lines)
    return ids[0] if ids else None


def _mode(lines: Sequence[str], display_id: str, number: int) -> str | None:
    """Return the display's mode ``number`` line, without its prefix."""
    prefix = f"  mode {number}: "
    found = False
    for line in lines:
        if display_id in line:
            found = True
        if found and line.startswith(prefix):
            return line[len(prefix) :].replace(f" {_CURRENT}", "")
    return None


def _current_mode(lines: Sequence[str], display_id: str) -> str | None:
    """Return the display's active mode line, without its prefix or marker."""
    found = False
    for line in lines:
        if display_id in line:
            found = True
        if found and _CURRENT in line:
            text = re.sub(r"^[ ]*mode [0-9]+: ", "", line)
            return re.sub(r"[ ]*" + _CURRENT + r"$", "", text)
    return None


def _mode_is_current(lines: Sequence[str], display_id: str, number: int) -> bool:
    """Report whether mode ``number`` is the display's active mode."""
    found = False
    for line in lines:
        if display_id in line:
            found = True
        if found and line.startswith(f"  mode {number}:") and _CURRENT in line:
            return True
    return False


def _display_block(lines: Sequence[str], display_id: str) -> list[str]:
    """Return the lines from the display's identifier to the next identifier."""
    block: list[str] = []
    found = False
    for line in lines:
        if line.startswith(f"{_ID_PREFIX} {display_id}"):
            found = True
        elif found and line.startswith(_ID_PREFIX):
            break
        if found:
            block.append(line)
    return block


def _modes(block: Sequence[str]) -> list[str]:
    """Return the mode strings a display block offers."""
    return [
        re.sub(r"^[ ]*mode [0-9]*: ", "", line)
        for line in block
        if line.startswith("  mode ")
    ]


def _target_size(target: str | None) -> tuple[int, int]:
    """Return the logical width and height an active mode string declares."""
    if target is None:
        return (0, 0)
    width = re.search(r"res:([0-9]+)x", target)
    height = re.search(r"res:[0-9]+x([0-9]+)", target)
    return (
        int(width.group(1)) if width is not None else 0,
        int(height.group(1)) if height is not None else 0,
    )


def _best_mode(modes: Sequence[str], width: int, height: int) -> str | None:
    """Return the shortest mode at least ``width`` wide that fits ``height``."""
    candidates: list[tuple[int, int, str]] = []
    for mode in modes:
        mode_width, mode_height = _mode_size(mode)
        if mode_width >= width and 0 < mode_height <= height:
            candidates.append((mode_width, mode_height, mode))
    if not candidates:
        return None
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1]))
    return candidates[0][2].replace(f" {_CURRENT}", "")


def _mode_size(mode: str) -> tuple[int, int]:
    """Return the resolution a mode string starts to describe."""
    marker = mode.find("res:")
    cross = mode.find("x")
    width = _leading_number(mode[marker + 4 :]) if marker >= 0 else 0
    height = _leading_number(mode[cross + 1 :]) if cross >= 0 else 0
    return (width, height)


def _leading_number(text: str) -> int:
    """Return the digits at the start of ``text``, or 0 when it has none."""
    match = re.match(r"[0-9]+", text)
    return int(match.group()) if match is not None else 0


def _apply(display_id: str, mode: str) -> bool:
    """Apply one mode inside the console session, or directly when headless."""
    user = _support.console_user()
    command = (DISPLAYPLACER, f"id:{display_id} {mode}")
    if user is None:
        argv = command
    else:
        argv = (_support.LAUNCHCTL, "asuser", user.uid, *command)
    return _support.run(argv).returncode == 0

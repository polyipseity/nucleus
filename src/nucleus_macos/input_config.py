"""Enable the symbolic input-source hotkeys without inventing plist state."""

import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "enable_symbolic_hotkey", "run")

"""The activation step name."""
NAME = "macos-configure-input-config"

"""The standard template default for each hotkey this step enables."""
_HOTKEYS = (
    (
        "60",
        (
            "<dict><key>enabled</key><false/><key>value</key><dict>"
            "<key>parameters</key><array><integer>32</integer><integer>49</integer>"
            "<integer>262144</integer></array><key>type</key><string>standard</string>"
            "</dict></dict>"
        ),
    ),
    (
        "61",
        (
            "<dict><key>enabled</key><false/><key>value</key><dict>"
            "<key>parameters</key><array><integer>32</integer><integer>49</integer>"
            "<integer>786432</integer></array><key>type</key><string>standard</string>"
            "</dict></dict>"
        ),
    ),
    (
        "176",
        (
            "<dict><key>enabled</key><false/><key>value</key><dict>"
            "<key>parameters</key><array><integer>32</integer><integer>55</integer>"
            "<integer>1048600</integer></array><key>type</key><string>SAE1.0</string>"
            "</dict></dict>"
        ),
    ),
)

"""The plist wrapper a default entry is extracted from."""
_HEADER = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
    '<plist version="1.0">\n'
)
"""The closing tag of the plist wrapper."""
_FOOTER = "</plist>\n"


def run(argv: Sequence[str]) -> int:
    """Enable all three hotkeys, then ask the system to apply them now."""
    if argv:
        _support.fail(NAME, "usage: macos-configure-input-config")
    for hotkey, entry in _HOTKEYS:
        enable_symbolic_hotkey(hotkey, entry)
    completed = _support.run((_support.ACTIVATE_SETTINGS, "-u"))
    if completed.returncode != 0:
        _support.fail(
            NAME,
            "activateSettings -u failed, input settings may apply on next login.",
        )
    _support.run((_support.KILLALL, "-HUP", "TISwitcher"))
    return 0


def enable_symbolic_hotkey(hotkey: str, default_entry: str) -> None:
    """Seed or update one hotkey while preserving an existing value binding."""
    override = os.environ.get("NUCLEUS_HOTKEY_TMPDIR", "")
    work = Path(override) if override else Path(tempfile.mkdtemp())
    try:
        plist = _plist(hotkey, work)
        value_plist = _value_plist(hotkey, default_entry, work)
        entry = _entry(hotkey, plist, value_plist, work)
        target = os.environ.get("NUCLEUS_HOTKEY_PLIST") or "com.apple.symbolichotkeys"
        completed = _support.run(
            (
                _support.DEFAULTS,
                "write",
                target,
                "AppleSymbolicHotKeys",
                "-dict-add",
                hotkey,
                entry.read_text(encoding="utf-8"),
            )
        )
        if completed.returncode != 0:
            _support.fail(NAME, f"failed to enable symbolic hotkey {hotkey}.")
    finally:
        if not override:
            shutil.rmtree(work, ignore_errors=True)


def _plist(hotkey: str, work: Path) -> Path:
    """Return the plist to edit, exporting the live domain when none is given."""
    override = os.environ.get("NUCLEUS_HOTKEY_PLIST")
    if bool(override):
        return Path(override)
    plist = work / "full.plist"
    completed = _support.capture(
        (_support.DEFAULTS, "export", "com.apple.symbolichotkeys", "-"),
        label=NAME,
    )
    if completed.returncode != 0:
        _support.fail(NAME, f"failed to read symbolic hotkey {hotkey}.")
    plist.write_text(completed.stdout, encoding="utf-8")
    return plist


def _value_plist(hotkey: str, default_entry: str, work: Path) -> Path:
    """Extract the default value dictionary templated for ``hotkey``."""
    default_plist = work / f"default-{hotkey}.plist"
    default_plist.write_text(_HEADER + default_entry + "\n" + _FOOTER, encoding="utf-8")
    value_plist = work / f"value-{hotkey}.plist"
    completed = _support.capture(
        (
            _support.PLUTIL,
            "-extract",
            "value",
            "xml1",
            "-o",
            str(value_plist),
            str(default_plist),
        ),
        label=NAME,
    )
    if completed.returncode != 0:
        completed = _support.capture(
            (
                _support.PLUTIL,
                "-extract",
                ".",
                "xml1",
                "-o",
                str(value_plist),
                str(default_plist),
            ),
            label=NAME,
        )
    if completed.returncode != 0:
        _support.fail(NAME, f"failed to build the default value for hotkey {hotkey}.")
    return value_plist


def _entry(hotkey: str, plist: Path, value_plist: Path, work: Path) -> Path:
    """Return the enabled entry, seeding only the fields the system consumes."""
    entry = work / f"entry-{hotkey}.plist"
    completed = _support.capture(
        (
            _support.PLUTIL,
            "-extract",
            f"AppleSymbolicHotKeys.{hotkey}",
            "xml1",
            "-o",
            str(entry),
            str(plist),
        ),
        label=NAME,
    )
    value = value_plist.read_text(encoding="utf-8")
    if completed.returncode != 0:
        _checked(NAME, _support.PLUTIL, "-create", "xml1", str(entry))
        _checked(
            NAME, _support.PLUTIL, "-insert", "enabled", "-bool", "YES", str(entry)
        )
        _checked(NAME, _support.PLUTIL, "-insert", "value", "-xml", value, str(entry))
        return entry
    has_value = (
        _support.capture(
            (_support.PLUTIL, "-extract", "value", "raw", str(entry)), label=NAME
        ).returncode
        == 0
    )
    if not has_value:
        _checked(NAME, _support.PLUTIL, "-insert", "value", "-xml", value, str(entry))
    _checked(NAME, _support.PLUTIL, "-replace", "enabled", "-bool", "YES", str(entry))
    return entry


def _checked(label: str, *argv: str) -> None:
    """Run a required command and fail with its stderr when it fails."""
    completed = _support.run(argv)
    if completed.returncode != 0:
        _support.fail(label, completed.stderr.strip() or f"{argv[0]} failed")

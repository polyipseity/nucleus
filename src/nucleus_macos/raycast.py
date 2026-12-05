"""Publish English-named app aliases under ``~/Applications`` for Raycast."""

from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "run")

"""The activation step name."""
NAME = "macos-install-raycast-aliases"

"""The alias name and the system app it points at."""
_ALIASES = (
    ("Books (English).app", "/System/Applications/Books.app"),
    ("Calculator (English).app", "/System/Applications/Calculator.app"),
    ("Calendar (English).app", "/System/Applications/Calendar.app"),
    ("Contacts (English).app", "/System/Applications/Contacts.app"),
    ("FaceTime (English).app", "/System/Applications/FaceTime.app"),
    ("Find My (English).app", "/System/Applications/FindMy.app"),
    ("Freeform (English).app", "/System/Applications/Freeform.app"),
    ("Home (English).app", "/System/Applications/Home.app"),
    ("Mail (English).app", "/System/Applications/Mail.app"),
    ("Maps (English).app", "/System/Applications/Maps.app"),
    ("Messages (English).app", "/System/Applications/Messages.app"),
    ("Music (English).app", "/System/Applications/Music.app"),
    ("Notes (English).app", "/System/Applications/Notes.app"),
    ("Photos (English).app", "/System/Applications/Photos.app"),
    ("Reminders (English).app", "/System/Applications/Reminders.app"),
    ("Safari (English).app", "/Applications/Safari.app"),
    ("TV (English).app", "/System/Applications/TV.app"),
    ("Weather (English).app", "/System/Applications/Weather.app"),
)


def run(argv: Sequence[str]) -> int:
    """Create every alias that has a target, protecting each managed symlink."""
    if argv:
        _support.fail(NAME, "usage: macos-install-raycast-aliases")
    directory = _support.home() / "Applications/Nucleus App Aliases"
    directory.mkdir(parents=True, exist_ok=True)
    for name, target in _ALIASES:
        ensure_alias(directory / name, Path(target))
    return 0


def ensure_alias(link: Path, target: Path) -> None:
    """Create or refresh one managed alias symlink."""
    if not target.exists():
        return
    if link.is_symlink():
        if link.readlink() == target:
            protect(link)
            return
        unprotect(link)
        link.unlink()
    elif link.exists():
        _support.warn(NAME, f"keeping unmanaged app alias path {link} (not a symlink).")
        return
    link.symlink_to(target)
    protect(link)


def protect(link: Path) -> None:
    """Set the immutable flag so an apply run owns the symlink."""
    completed = _support.run((_support.CHFLAGS, "-h", "uchg", str(link)))
    if completed.returncode != 0:
        _fail_flag(link, "protect", "uchg", completed.stderr)


def unprotect(link: Path) -> None:
    """Clear the immutable flag before replacing the symlink."""
    completed = _support.run((_support.CHFLAGS, "-h", "nouchg", str(link)))
    if completed.returncode != 0:
        _fail_flag(link, "clear", "uchg", completed.stderr)


def _fail_flag(link: Path, verb: str, flag: str, output: str) -> None:
    """Report a failed flag change in the shape the shell helper used."""
    detail = f": {output.strip()}" if output.strip() else ""
    _support.fail(NAME, f"could not {verb} symlink {link} with {flag}{detail}")

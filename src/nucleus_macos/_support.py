"""Shared helpers for the ported macOS activation steps.

Every step lives in its own module and exposes ``run(argv) -> int``. Nix calls
the package with ``python -m nucleus_macos <module>``, so this file owns the
process runner and the F1 output grammar the activation expects.
"""

import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

"""Public API of this module."""
__all__ = (
    "ACTIVATE_SETTINGS",
    "CHFLAGS",
    "DEFAULTS",
    "KILLALL",
    "LAUNCHCTL",
    "PLISTBUDDY",
    "PLUTIL",
    "SUDO",
    "XATTR",
    "ActivationError",
    "ConsoleUser",
    "asuser",
    "console_user",
    "create_directory",
    "create_file",
    "entry",
    "error",
    "fail",
    "fda_warning",
    "home",
    "make_writable",
    "notice",
    "remove_tree",
    "run",
    "say",
    "user_root",
    "warn",
)

"""The ``defaults`` tool."""
DEFAULTS = "/usr/bin/defaults"

"""The ``chflags`` tool."""
CHFLAGS = "/usr/bin/chflags"

"""The ``plutil`` tool."""
PLUTIL = "/usr/bin/plutil"

"""The ``killall`` tool."""
KILLALL = "/usr/bin/killall"

"""The ``xattr`` tool."""
XATTR = "/usr/bin/xattr"

"""The ``PlistBuddy`` tool."""
PLISTBUDDY = "/usr/libexec/PlistBuddy"

"""The job-control tool that enters another session."""
LAUNCHCTL = "/bin/launchctl"

"""The privilege-switch tool a session command runs under."""
SUDO = "/usr/bin/sudo"

"""The SystemAdministration preference reloader."""
ACTIVATE_SETTINGS = (
    "/System/Library/PrivateFrameworks/SystemAdministration.framework"
    "/Resources/activateSettings"
)


class ActivationError(Exception):
    """A step failure that ``entry`` turns into exit status 1."""


@dataclass(frozen=True)
class ConsoleUser:
    """The logged-in console session's user, and the uid that session runs as."""

    uid: str
    name: str


def console_user() -> ConsoleUser | None:
    """Return the console session's user, or ``None`` for a headless run.

    WHY stat on ``/dev/console`` rather than ``id`` on a name: the device's owner
    is the session's user, so every caller resolves it the same way regardless of
    ordering. A root-owned or missing device means no session is attached.
    """
    try:
        owned = run(("/usr/bin/stat", "-f%u", "/dev/console"))
    except OSError:
        return None
    uid = owned.stdout.strip()
    if owned.returncode != 0 or not uid or uid == "0":
        return None
    try:
        named = run(("/usr/bin/id", "-un", uid))
    except OSError:
        return None
    name = named.stdout.strip()
    if named.returncode != 0 or not name:
        return None
    return ConsoleUser(uid, name)


def asuser(
    user: ConsoleUser, argv: Sequence[str], *, switch_user: bool = True
) -> tuple[str, ...]:
    """Return ``argv`` wrapped to run inside the console user's session.

    ``switch_user`` adds the ``sudo -H -u`` hop, for a command that must read the
    user's home and defaults rather than root's. A caller that only needs the
    session's window-server connection leaves it off, exactly as the shell steps
    did.
    """
    prefix = (LAUNCHCTL, "asuser", user.uid)
    if not switch_user:
        return (*prefix, *argv)
    return (*prefix, SUDO, "-H", "-u", user.name, *argv)


def home() -> Path:
    """Return the invoking user's home directory."""
    return Path.home()


def user_root() -> Path:
    """Return the macOS USER root, honouring the environment override."""
    override = os.environ.get("NUCLEUS_USER_ROOT")
    if override:
        return Path(override)
    return home() / "Library/Application Support/nucleus"


def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` without a shell and return its captured result."""
    return subprocess.run(list(argv), capture_output=True, text=True)


def entry(main: Callable[[Sequence[str]], int], argv: Sequence[str]) -> int:
    """Run a step's ``main`` and turn its reported failure into status 1."""
    try:
        return main(argv)
    except ActivationError:
        return 1


def say(label: str, message: str) -> None:
    """Write one stdout line in the prefix form ``lib.sh`` used."""
    print(f"{label}: {message}")


def notice(label: str, message: str) -> None:
    """Write one stdout notice line in the prefix form ``lib.sh`` used."""
    print(f"{label}: [notice] {message}")


def warn(label: str, message: str) -> None:
    """Write one stderr warning line in the prefix form ``lib.sh`` used."""
    print(f"{label}: warning: {message}", file=sys.stderr)


def error(label: str, message: str) -> None:
    """Write one stderr error line in the prefix form ``lib.sh`` used."""
    print(f"{label}: error: {message}", file=sys.stderr)


def fail(label: str, message: str) -> NoReturn:
    """Report ``message`` and end the step with a failure."""
    error(label, message)
    raise ActivationError(message)


def fda_warning(label: str, target: str, emitted: bool) -> bool:
    """Print the Full Disk Access guide once per run and return the new state."""
    if emitted:
        return emitted
    error(
        label,
        f"Full Disk Access Required: Nucleus cannot write {target} "
        "from this terminal session.",
    )
    say(label, "To fix this:")
    say(label, "  1. Open System Settings > Privacy & Security > Full Disk Access")
    say(label, "  2. Toggle On for your terminal emulator")
    say(
        label,
        "  3. If already enabled, remove and re-add it, then restart the terminal",
    )
    return True


def create_directory(path: Path, label: str, emitted: bool) -> bool:
    """Create ``path`` as a directory, explaining a refused write once."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except PermissionError as cause:
        emitted = fda_warning(label, str(path), emitted)
        fail(label, f"failed to create {path} ({cause}).")
    except OSError as cause:
        fail(label, f"failed to create {path} ({cause}).")
    return emitted


def create_file(path: Path, label: str, emitted: bool) -> bool:
    """Create ``path`` as an empty file, explaining a refused write once."""
    try:
        path.touch()
    except PermissionError as cause:
        emitted = fda_warning(label, str(path), emitted)
        fail(label, f"failed to create {path} ({cause}).")
    except OSError as cause:
        fail(label, f"failed to create {path} ({cause}).")
    return emitted


def make_writable(path: Path, label: str, emitted: bool) -> bool:
    """Add the owner write bit to ``path`` and everything under it.

    WHY: a deployed copy inherits the store's read-only mode bits, and removing or
    replacing it needs write permission on each directory in the tree.
    """
    if not path.exists():
        return emitted
    try:
        for root, directories, files in os.walk(path):
            os.chmod(root, os.stat(root).st_mode | stat.S_IWUSR)
            for name in (*directories, *files):
                child = Path(root) / name
                if not child.is_symlink():
                    os.chmod(child, os.stat(child).st_mode | stat.S_IWUSR)
    except PermissionError as cause:
        emitted = fda_warning(label, str(path), emitted)
        fail(label, f"failed to make {path} writable ({cause}).")
    except OSError as cause:
        fail(label, f"failed to make {path} writable ({cause}).")
    return emitted


def remove_tree(path: Path, label: str) -> None:
    """Remove a previous deployment, which a first apply does not have."""
    if not path.exists() and not path.is_symlink():
        return
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            shutil.rmtree(path)
    except OSError as cause:
        fail(label, f"failed to remove {path} ({cause}).")

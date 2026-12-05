"""Shared helpers for the ported macOS activation steps.

Every step lives in its own module and exposes ``run(argv) -> int``. Nix calls
the package with ``python -m nucleus_macos <module>``, so this file owns the
process runner and the F1 output grammar the activation expects.
"""

import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn

"""Public API of this module."""
__all__ = (
    "ACTIVATE_SETTINGS",
    "CHFLAGS",
    "DEFAULTS",
    "KILLALL",
    "PLISTBUDDY",
    "PLUTIL",
    "XATTR",
    "ActivationError",
    "create_directory",
    "create_file",
    "entry",
    "error",
    "fail",
    "fda_warning",
    "home",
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

"""The SystemAdministration preference reloader."""
ACTIVATE_SETTINGS = (
    "/System/Library/PrivateFrameworks/SystemAdministration.framework"
    "/Resources/activateSettings"
)


class ActivationError(Exception):
    """A step failure that ``entry`` turns into exit status 1."""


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
    """Write one stdout line in the prefix form ``lib.sh`` uses."""
    print(f"{label}: {message}")


def warn(label: str, message: str) -> None:
    """Write one stderr warning line in the prefix form ``lib.sh`` uses."""
    print(f"{label}: warning: {message}", file=sys.stderr)


def error(label: str, message: str) -> None:
    """Write one stderr error line in the prefix form ``lib.sh`` uses."""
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

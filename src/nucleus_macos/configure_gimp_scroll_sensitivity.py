"""Set the user's GIMP drag-zoom speed to 25.0, the closest supported control.

Mouse-wheel zoom on macOS uses native scroll deltas and has no equivalent
persisted sensitivity token, so ``drag-zoom-speed`` is the closest supported
persistent control. Upstream's default is ``100.0``.

The target is the ``major.minor`` branch of the provisioned ``GIMP.app`` rather
than a hardcoded version list, so an upgrade keeps working. That branch comes
from the bundle's ``CFBundleShortVersionString``: ``3.2.4`` becomes ``3.2``. An
undeterminable version warns and skips, because writing a guessed branch would
create a profile GIMP never reads.

Only the ``drag-zoom-speed`` token is touched, so every other user setting
survives, and the file goes back to the console session's user, because this step
runs as root during the system activation.
"""

import re
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("run",)

"""The label every line from this step carries."""
_LABEL = "gimp"

"""The ownership tool, which the system activation runs as root."""
_CHOWN = "/usr/sbin/chown"

"""The bundle whose version branch decides the profile directory."""
_BUNDLE = Path("/Applications/GIMP.app")

"""The preferences directory, inside the bundle's version branch, in the home."""
_PROFILE = "Library/Application Support/GIMP"

"""The preferences file the token lives in."""
_SETTINGS = "gimprc"

"""The drag-zoom speed this step converges, against upstream's ``100.0``."""
_TARGET = "25.0"

"""The token line, which replaces whatever value the file already carries."""
_TOKEN = f"(drag-zoom-speed {_TARGET})"

"""A line assigning the token, whatever value it currently carries."""
_ASSIGNMENT = re.compile(r"^\(drag-zoom-speed\s+[^)]*\)$")


def run(argv: Sequence[str]) -> int:
    """Converge the token for the console session's user, and skip when headless.

    ``argv`` carries no flags; the activation script passes none.
    """
    if argv:
        _support.error(_LABEL, f"unexpected argument {argv[0]!r}")
        return 2
    user = _support.console_user()
    if user is None:
        return 0
    branch = _version_branch()
    if not branch:
        _support.warn(
            _LABEL,
            "unable to determine installed GIMP major.minor version from "
            f"{_BUNDLE}, skipping sensitivity convergence",
        )
        return 0
    directory = _console_home(user.name) / _PROFILE / branch
    settings = directory / _SETTINGS
    _create_directory(directory)
    if not settings.is_file():
        _create_file(settings)
    _converge_token(settings)
    _give_to_console_user(settings, user.name, _console_group(user.name))
    return 0


def _console_home(name: str) -> Path:
    """Return the console user's home as the directory service records it."""
    recorded = _support.capture(
        ("/usr/bin/dscl", ".", "-read", f"/Users/{name}", "NFSHomeDirectory"),
        label=_LABEL,
    )
    if recorded.returncode == 0:
        fields = recorded.stdout.split()
        if len(fields) >= 2:
            return Path(fields[1])
    return Path("/Users") / name


def _console_group(name: str) -> str:
    """Return the console user's primary group name, or an empty string.

    WHY an empty string is tolerated: ``id -gn`` fails once the console session
    has ended, and the ownership write then changes only the owner.
    """
    named = _support.capture(("/usr/bin/id", "-gn", name), label=_LABEL)
    return named.stdout.strip() if named.returncode == 0 else ""


def _version_branch() -> str:
    """Return the ``major.minor`` branch of the installed GIMP bundle.

    An absent bundle or an unreadable version is an empty string, which the
    caller turns into a warning rather than a failure: a host that has not
    deployed GIMP yet has nothing to converge.
    """
    if not _BUNDLE.is_dir():
        return ""
    version = _support.capture(
        (
            _support.DEFAULTS,
            "read",
            str(_BUNDLE / "Contents/Info"),
            "CFBundleShortVersionString",
        ),
        label=_LABEL,
    )
    if version.returncode != 0:
        return ""
    parts = version.stdout.strip().split(".")
    if len(parts) < 2:
        return ""
    return f"{parts[0]}.{parts[1]}"


def _create_directory(directory: Path) -> None:
    """Create the profile directory, failing the step when it cannot be created."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as cause:
        _support.fail(_LABEL, f"failed to create {directory}, {cause}")


def _create_file(settings: Path) -> None:
    """Create an empty profile file, failing the step when it cannot be created."""
    try:
        settings.touch()
    except OSError as cause:
        _support.fail(_LABEL, f"failed to create {settings}, {cause}")


def _converge_token(settings: Path) -> None:
    """Replace every line assigning the token, or append one when none does."""
    try:
        lines = settings.read_text(encoding="utf-8").split("\n")
    except OSError as cause:
        _support.fail(_LABEL, f"failed to read {settings}, {cause}")
    if any(_ASSIGNMENT.match(line) for line in lines):
        replaced = [_TOKEN if _ASSIGNMENT.match(line) else line for line in lines]
        try:
            settings.write_text("\n".join(replaced), encoding="utf-8")
        except OSError as cause:
            _support.fail(
                _LABEL, f"failed to update drag-zoom-speed in {settings}, {cause}"
            )
        return
    try:
        with settings.open("a", encoding="utf-8") as handle:
            handle.write(f"\n{_TOKEN}\n")
    except OSError as cause:
        _support.fail(
            _LABEL, f"failed to append drag-zoom-speed to {settings}, {cause}"
        )


def _give_to_console_user(settings: Path, name: str, group: str) -> None:
    """Hand the file to the console session's user, and to its group when known."""
    owner = f"{name}:{group}" if group else name
    completed = _support.run((_CHOWN, owner, str(settings)))
    if completed.returncode != 0:
        _support.fail(
            _LABEL,
            f"failed to set ownership on {settings}, {completed.stderr.strip()}",
        )

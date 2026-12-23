"""Managed Windows PATH directories.

Each getter joins one directory below the invoking user's profile. The
environment arrives as a ``Mapping[str, str]`` instead of being read from
``os.environ``, so an unset-variable case is testable on any host without
pretending to own a profile. A null or empty profile path raises rather than
returning a relative path, because a relative path would silently name the
working directory instead of the managed one.
"""

from collections.abc import Mapping
from pathlib import Path

"""Public API of this module."""
__all__ = (
    "MANAGED_BIN_COMPONENTS",
    "ManagedPathError",
    "harness_python_exe",
    "host_path",
    "llvm_bin_dir",
    "managed_bin_dir",
    "managed_path_directories",
    "profile_dir",
    "program_data",
    "scoop_shims_dir",
    "user_root",
)

"""The component names ``managed_bin_dir`` accepts."""
MANAGED_BIN_COMPONENTS = ("bun", "cargo", "local")

"""The LLVM bin directory, which no environment variable reaches."""
_LLVM_BIN_DIR = "C:\\Program Files\\LLVM\\bin"

"""The USER root directory name below ``%LOCALAPPDATA%``."""
_USER_ROOT_NAME = "nucleus"

"""The managed harness interpreter's segments below the USER root."""
_HARNESS_PYTHON = ("envs", "harness-python", "Scripts", "python.exe")


class ManagedPathError(RuntimeError):
    """A managed directory that the environment does not define."""


def _join(parent: str | None, *segments: str) -> str:
    """Join ``segments`` below ``parent``, refusing a null or empty parent."""
    if not bool(parent):
        reason = "null" if parent is None else "an empty string"
        raise ManagedPathError(
            f"Cannot bind argument to parameter 'Path' because it is {reason}."
        )
    return "\\".join((parent, *segments))


def managed_bin_dir(name: str, environ: Mapping[str, str]) -> str:
    """Return the managed bin directory for component ``name``.

    ``$HOME`` is the profile directory on Windows, so ``USERPROFILE`` names the
    same profile when a non-PowerShell process leaves ``HOME`` unset.
    """
    if name not in MANAGED_BIN_COMPONENTS:
        raise ManagedPathError(
            f"'{name}' is not one of: {', '.join(MANAGED_BIN_COMPONENTS)}"
        )
    profile = environ.get("HOME") or environ.get("USERPROFILE")
    return _join(profile, f".{name}\\bin")


def managed_path_directories(environ: Mapping[str, str]) -> str:
    """Return the managed bin entries the session's ``PATH`` carries.

    The value is a Windows ``PATH`` whatever host runs this, so it splits on
    ``;`` rather than on the running platform's separator.
    """
    entries = (
        entry
        for entry in environ.get("PATH", "").split(";")
        if "\\nucleus\\bin".casefold() in entry.casefold()
    )
    return ";".join(entries)


def profile_dir(environ: Mapping[str, str]) -> str:
    """Return the invoking user's profile directory as a Windows path string.

    ``USERPROFILE`` answers first because a Windows process may leave ``HOME``
    unset or point it elsewhere; ``HOME`` names the profile when it is absent.
    A blank value is a hard error rather than an invented directory.
    """
    profile = environ.get("USERPROFILE") or environ.get("HOME")
    if profile is None or not profile.strip():
        raise ManagedPathError(
            "neither USERPROFILE nor HOME names the profile directory"
        )
    return profile


def program_data(environ: Mapping[str, str]) -> str:
    """Return the machine-wide ProgramData directory, ``%PROGRAMDATA%``.

    A blank ``PROGRAMDATA`` is a hard error: without it the machine directory is
    undefined on this host, and guessing one would write elsewhere.
    """
    value = environ.get("PROGRAMDATA", "")
    if not value.strip():
        raise ManagedPathError(
            "PROGRAMDATA is unset; the machine program data directory is undefined"
        )
    return value


def scoop_shims_dir(environ: Mapping[str, str]) -> str:
    """Return ``%USERPROFILE%\\scoop\\shims``, the Scoop shims directory."""
    return _join(environ.get("USERPROFILE"), "scoop\\shims")


def llvm_bin_dir() -> str:
    """Return the LLVM bin directory, ``C:\\Program Files\\LLVM\\bin``."""
    return _LLVM_BIN_DIR


def user_root(environ: Mapping[str, str]) -> str:
    """Return the nucleus USER root, ``%LOCALAPPDATA%\\nucleus``.

    A blank ``LOCALAPPDATA`` is a hard error: without it the USER root is
    undefined on this host, and guessing one would write elsewhere.
    """
    local = environ.get("LOCALAPPDATA", "")
    if not local.strip():
        raise ManagedPathError(
            "Get-NucleusUserRoot: %LOCALAPPDATA% is unset; "
            "the nucleus USER root is undefined on this host"
        )
    return _join(local, _USER_ROOT_NAME)


def host_path(value: str) -> Path:
    """Return one of this module's Windows path strings as a path here.

    WHY the drive keeps its separator: splitting on the separator leaves a bare
    ``C:`` segment, and joining a drive-relative segment drops the root
    separator, so ``C:\\Users`` would become ``C:Users``, a path outside the
    root. A POSIX host keeps every backslash as one component name, which the
    split also answers.
    """
    segments = value.split("\\")
    if len(segments[0]) == 2 and segments[0].endswith(":"):
        segments[0] = f"{segments[0]}\\"
    return Path(*segments)


def harness_python_exe(environ: Mapping[str, str], root: str | None = None) -> str:
    """Return the managed harness interpreter below the USER root.

    ``root`` overrides the USER root for tests that must not depend on the
    host's own root.
    """
    user_root_dir = user_root(environ) if root is None else root
    return _join(user_root_dir, *_HARNESS_PYTHON)

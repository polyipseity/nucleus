"""The managed harness Python venv and the single pinned package it carries.

``Invoke-HarnessPythonSetup`` becomes ``setup_harness_python`` here: create
``<USER root>\\envs\\harness-python`` with uv when its interpreter is missing,
install the PyYAML version pinned at ``uv.pyyaml`` in
``src/lockfiles/lockfile.json``, and prepend the venv ``Scripts`` directory to
the current session ``PATH``.

WHY the interpreter holds PyYAML and nothing else: the venv exists so the model
merge tool can import YAML without depending on a system interpreter or on the
global uv tool set, so the pin is the lockfile's and no other distribution is
installed here. Adding a package would change what that tool resolves.

A missing lockfile, a missing pin, a missing uv, and a failed uv call are hard
errors: the original reported each on stderr and then threw, which this module
keeps by reporting and raising.
"""

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, cast

from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows.managed_paths import harness_python_exe

"""Public API of this module."""
__all__ = ("HarnessPythonSetupError", "HarnessPythonVenv", "setup_harness_python")

"""The command label the guard lines carry, as the original spelled it."""
_COMMAND = "Invoke-HarnessPythonSetup"

"""The command label a failed uv child carries, as the original's ``Write-NucleusError`` did."""
_UV_COMMAND = "uv"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile section holding the uv pins."""
_LOCKFILE_KEY = "uv"

"""The one distribution the harness interpreter holds, and the lockfile key pinning it.

WHY one constant: this name is deliberately the venv's whole package set, so the
key it is read from and the spec it is installed as cannot drift apart.
"""
_PACKAGE = "pyyaml"

"""The uv executable names the original probed, in its order."""
_UV_FILES = ("uv.exe", "uv.cmd", "uv.ps1", "uv")

"""The session variable holding the search path uv and the venv resolve through."""
_PATH = "PATH"

"""The environment variable naming the checkout that holds the lockfile."""
_REPO_ROOT = "NUCLEUS_REPO_ROOT"


class HarnessPythonSetupError(Exception):
    """A harness Python setup step that cannot be completed."""


@dataclass(frozen=True, slots=True)
class HarnessPythonVenv:
    """The managed harness venv a successful setup leaves behind."""

    venv_python: str
    """The venv's interpreter, the path the install and the report name."""
    venv_scripts_dir: str
    """The venv's ``Scripts`` directory, which joins the session ``PATH``."""
    pyyaml_version: str
    """The ``pyyaml`` version the lockfile pinned and the venv installed."""


def setup_harness_python(
    *,
    lockfile_path: Path | None = None,
    user_root: str | None = None,
    uv_path: str | None = None,
) -> HarnessPythonVenv:
    """Provision the harness venv and install its pinned PyYAML, returning it.

    ``lockfile_path`` overrides the repository lockfile, which otherwise resolves
    from ``NUCLEUS_REPO_ROOT`` or from the checkout this module ships in.
    ``user_root`` overrides the nucleus USER root, so a test leaves the real venv
    untouched, and an empty one fails as the original's empty ``-UserRoot`` did.
    ``uv_path`` overrides the uv executable, so a test drives a recording shim
    instead of the uv on ``PATH``.

    The venv is created only when its interpreter is missing, the pinned package
    installs on every call, and its ``Scripts`` directory is prepended to the
    session ``PATH`` unless it is already there. The lockfile and its pin are
    read before uv is probed, in the original's order.
    """
    version = _pyyaml_pin(_lockfile(lockfile_path))
    uv = _uv_executable(os.environ, uv_path)

    venv_python = harness_python_exe(os.environ, user_root)
    venv_scripts_dir = _parent(venv_python)
    venv_dir = _parent(venv_scripts_dir)
    interpreter = Path(venv_python)
    if not interpreter.is_file():
        Path(venv_dir).parent.mkdir(parents=True, exist_ok=True)
        completed = process.run((uv, "venv", venv_dir), check=False)
        if not completed.ok:
            _fail(
                _UV_COMMAND,
                f"'uv venv {venv_dir}' failed (exit {completed.returncode})",
            )
        if not interpreter.is_file():
            _fail(_COMMAND, f"uv venv did not create '{venv_python}'")

    spec = f"{_PACKAGE}=={version}"
    completed = process.run(
        (uv, "pip", "install", "--python", venv_python, spec), check=False
    )
    if not completed.ok:
        _fail(
            _UV_COMMAND,
            f"'uv pip install --python {venv_python} {spec}' failed "
            f"(exit {completed.returncode})",
        )

    _prepend_session(venv_scripts_dir)
    return HarnessPythonVenv(
        venv_python=venv_python,
        venv_scripts_dir=venv_scripts_dir,
        pyyaml_version=version,
    )


def _lockfile(lockfile_path: Path | None) -> Path:
    """Return the lockfile to read, defaulting to the repository's own.

    The original read ``NUCLEUS_REPO_ROOT`` first and walked five directories
    above ``src/platforms/Windows/modules/setup`` only when it was blank; the
    same directory is two above ``src/nucleus_windows`` here. ``Resolve-Path``
    normalized the walk without following a symlink, which ``abspath``
    reproduces.
    """
    if lockfile_path is not None:
        return lockfile_path
    from_environment = os.environ.get(_REPO_ROOT, "")
    if from_environment.strip():
        return Path(os.path.abspath(from_environment)) / _LOCKFILE
    return Path(__file__).resolve().parents[2] / _LOCKFILE


def _pyyaml_pin(lockfile_path: Path) -> str:
    """Return the ``pyyaml`` version the lockfile pins, or fail naming the file.

    A lockfile that is not a file is the original's ``Test-Path`` guard. A pin
    that is absent, blank, or not a string is one error, as ``-isnot [string]``
    and the whitespace test were. A malformed lockfile raises, which is what
    ``ConvertFrom-Json`` did under the caller's error preference.
    """
    if not lockfile_path.is_file():
        _fail(_COMMAND, f"lockfile not found at '{lockfile_path}'")
    document = _object(jsonio.read(lockfile_path))
    section = _object(_lookup(document or {}, _LOCKFILE_KEY))
    version = _lookup(section or {}, _PACKAGE)
    if not isinstance(version, str) or not version.strip():
        _fail(
            _COMMAND,
            f"lockfile uv.{_PACKAGE} pin is missing at '{lockfile_path}'",
        )
    return version


def _uv_executable(environ: Mapping[str, str], uv_path: str | None) -> str:
    """Return the uv executable to spawn, or fail as the original's guards did.

    An explicit ``uv_path`` must be a file, as the original's ``-UvPath`` did.
    Otherwise the probe walks ``PATH`` directly, because ``Get-Command`` kept a
    session cache whose stale entry would hide the uv installed earlier in the
    same bootstrap process.
    """
    if uv_path is not None:
        if not Path(uv_path).is_file():
            _fail(_COMMAND, f"uv executable not found at '{uv_path}'")
        return uv_path
    uv = _uv_on_path(environ)
    if not uv:
        _fail(
            _COMMAND,
            "uv not found on PATH; install uv before setting up the harness "
            "Python venv",
        )
    return uv


def _uv_on_path(environ: Mapping[str, str]) -> str:
    """Return the first uv executable on ``PATH`` in the original's probe order."""
    for directory in environ.get(_PATH, "").split(os.pathsep):
        if not directory.strip():
            continue
        for name in _UV_FILES:
            candidate = Path(directory) / name
            if candidate.is_file():
                return str(candidate)
    return ""


def _parent(path: str) -> str:
    """Return the containing directory of ``path``, as ``Split-Path -Parent`` did.

    WHY string splitting: the managed paths are built with the separators
    Windows uses, which ``pathlib`` would not split on a POSIX host.
    """
    return path.rsplit("\\", maxsplit=1)[0]


def _prepend_session(venv_scripts_dir: str) -> None:
    """Prepend ``venv_scripts_dir`` to this session's ``PATH`` once.

    WHY one function, with no file written in it: this prepend is the only
    Windows-only side effect of this module, so it stays where a non-Windows
    caller can see it. The presence test is the case-insensitive substring the
    original's ``-notlike`` was, so a directory already anywhere on ``PATH`` is
    not added a second time.
    """
    current = os.environ.get(_PATH, "")
    if venv_scripts_dir.casefold() in current.casefold():
        return
    os.environ[_PATH] = f"{venv_scripts_dir}{os.pathsep}{current}"


def _lookup[T](mapping: Mapping[str, T], key: str) -> T | None:
    """Return the value ``mapping`` holds under ``key``, matched case-insensitively.

    WHY: the original read the lockfile with PowerShell's member lookup, which
    ignores case, so a differently cased spelling finds the same entry.
    """
    if key in mapping:
        return mapping[key]
    folded = key.casefold()
    for name, value in mapping.items():
        if name.casefold() == folded:
            return value
    return None


def _object(value: JSON) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def _fail(command: str, message: str) -> NoReturn:
    """Report ``message`` on stderr under ``command`` and raise it.

    The original reported under a command name and then threw the bare message,
    so the raised text carries no prefix.
    """
    _emit(command, message, Level.ERROR)
    raise HarnessPythonSetupError(message)


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

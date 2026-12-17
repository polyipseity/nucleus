"""The managed dev root and the prek Git hooks a repository declares.

Two PowerShell functions become one module. ``Initialize-DevDirectory`` creates
``%USERPROFILE%\\dev`` the way the MacBook and NixOS activations create
``~/dev``, and ``Install-PrekHook`` runs ``prek install --quiet`` in a
repository that opts into prek through ``prek.toml``.

A repository that opts into prek must not silently lose its hooks, so a
repository whose ``prek.toml`` exists and whose prek cannot be resolved reports
the problem and raises rather than returning. The accepted input, the console
lines, and the failure messages are the originals'.
"""

import os
import shutil
import sys
from pathlib import Path

from nucleus.core import output, process
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("DevSetupError", "initialize_dev_directory", "install_prek_hook")

"""The command label the dev-root lines carry."""
_DEV_COMMAND = "provision-devdirectory"

"""The command label the prek lines carry."""
_PREK_COMMAND = "prek"

"""The managed dev root's name below the user profile."""
_DEV_DIRECTORY = "dev"

"""The file a repository uses to opt into prek."""
_PREK_CONFIG = "prek.toml"

"""The program names probed on ``PATH``, in the original's order."""
_PREK_NAMES = ("prek.exe", "prek")

"""The arguments that install the hooks, quietened as the original passed them."""
_PREK_ARGUMENTS = ("install", "--quiet")


class DevSetupError(Exception):
    """A dev-root or prek installation step that cannot be completed."""


def initialize_dev_directory(*, enabled: bool = True) -> None:
    """Create the managed dev root, ``<user profile>/dev``, unless it exists.

    ``enabled`` false reports the skip and touches nothing. The call is
    idempotent: an existing directory is reported and left alone, so a second
    apply run writes nothing.
    """
    if not enabled:
        _emit(_DEV_COMMAND, "Initialize-DevDirectory: disabled; skipping", None)
        return
    dev_directory = Path.home() / _DEV_DIRECTORY
    if dev_directory.is_dir():
        _emit(_DEV_COMMAND, f"{dev_directory} already exists; skipping", None)
        return
    _create_directory(dev_directory)
    _emit(_DEV_COMMAND, f"created {dev_directory}", None)


def install_prek_hook(
    *,
    repository_root: str | Path,
    prek_executable_path: str | None = None,
) -> None:
    """Install the prek-managed Git hooks of the repository at ``repository_root``.

    A repository without ``prek.toml`` opts out and is left untouched, which
    makes the call idempotent: ``prek install`` itself re-writes existing hook
    shims safely. ``prek_executable_path`` is an optional resolved executable, so
    the first apply after installation does not depend on the session ``PATH``
    already carrying prek; a blank value falls back to the ``PATH`` probe.
    """
    if not Path(repository_root).is_dir():
        raise DevSetupError(
            f"Install-PrekHook: repository root not found: {repository_root}"
        )
    # WHY the absolute spelling: the original resolved the root with
    # ``Resolve-Path``, which normalizes without following a symlink, so the
    # child's working directory keeps the spelling the caller handed in.
    resolved_root = Path(os.path.abspath(repository_root))
    prek_config = resolved_root / _PREK_CONFIG
    if not prek_config.is_file():
        return
    prek_executable = (
        prek_executable_path.strip() if bool(prek_executable_path) else ""
    ) or _prek_on_path()
    if not prek_executable:
        _emit(
            _PREK_COMMAND,
            "prek executable not found; cannot install the Git hooks declared by "
            f"{prek_config}",
            Level.ERROR,
        )
        raise DevSetupError(
            "Install-PrekHook: prek executable not found (looked for prek.exe and "
            "prek on PATH, and no -PrekExecutablePath was supplied)"
        )
    completed = process.run(
        (prek_executable, *_PREK_ARGUMENTS),
        cwd=resolved_root,
        check=False,
    )
    if not completed.ok:
        raise DevSetupError(
            f"prek install failed with exit code {completed.returncode}"
        )


def _prek_on_path() -> str:
    """Return the first of :data:`_PREK_NAMES` that ``PATH`` resolves, or an empty string."""
    for name in _PREK_NAMES:
        found = shutil.which(name)
        if bool(found):
            return found
    return ""


def _create_directory(path: Path) -> None:
    """Create ``path`` and any missing parent directory.

    WHY: creating the dev root in the user profile at apply time is the one
    Windows-only side effect of this module -- the MacBook and NixOS activations
    create ``~/dev`` from Nix -- so it stays behind this single function.
    """
    path.mkdir(parents=True, exist_ok=True)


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

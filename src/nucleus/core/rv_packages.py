"""Sync rv packages from a committed lockfile, on either host.

``Provision-RvPackages.ps1`` and ``provision-rv-packages.sh`` answered the same
question, so the logic lives here and each host keeps only its front door. An
absent manifest is a no-op, a present manifest without rv is a hard error, and an
absent lockfile is generated and reported as needing a commit. A present lockfile
is synced with ``--locked``, so drift fails the apply instead of quietly
rewriting the pin.

WHY rv at all: it is the Windows-first gap fallback. When the POSIX gap manifest
has no dependencies the provisioner no-ops, and when it does, the committed
``rv.lock`` makes the sync deterministic.
"""

import os
import shutil
import sys
from collections.abc import Callable, Sequence
from contextlib import chdir
from pathlib import Path

from nucleus.core import output, process, roots
from nucleus.core.output import Level
from nucleus.core.platform_ import current_host

"""Public API of this module."""
__all__ = ("RvPackagesError", "rv_packages")

"""The command name every line reports under."""
_COMMAND = "rv-packages"

"""The rv project's directory, relative to the repository root."""
_PROJECT_DIR = Path("src", "lockfiles", "rv")

"""The manifest whose presence selects the project."""
_MANIFEST = "rproject.toml"

"""The lockfile the sync writes, and the one it is pinned to when present."""
_LOCKFILE = "rv.lock"

"""The environment variable that relocates rv's package library."""
_LIBRARY_ENV = "RV_LIBRARY_DIR"

"""The library directory's segments below the nucleus USER root."""
_LIBRARY = ("rv", "library")


class RvPackagesError(RuntimeError):
    """The rv project cannot be synced, so the apply step stops."""


def rv_packages(
    repo_root: Path,
    *,
    enabled: bool,
    rv_exe: str = "",
    run: Callable[[Sequence[str]], int] | None = None,
) -> None:
    """Sync the rv project below ``repo_root`` from its committed lockfile.

    ``rv_exe`` names the executable; a blank value resolves ``rv`` on ``PATH``
    and an unresolved one is a hard error, because a host that declares the
    manifest but cannot sync it has a real gap rather than nothing to do.
    ``run`` overrides the subprocess call, so the sync is exercised without an
    rv binary on the host.

    Raises:
        RvPackagesError: When rv is missing, the sync fails, or it leaves no
            usable lockfile behind.
    """
    if not enabled:
        _emit("disabled - skipping rv package provisioning", Level.NOTICE)
        return
    project_dir = repo_root.joinpath(*_PROJECT_DIR.parts)
    manifest = project_dir / _MANIFEST
    if not manifest.is_file():
        _emit(f"no rv manifest at {manifest}; skipping")
        return
    binary = rv_exe.strip() or shutil.which("rv") or ""
    if not binary or not Path(binary).is_file():
        _fail(f"rv binary not found: {binary}")
    lockfile = project_dir / _LOCKFILE
    _library_dir()
    call = _run if run is None else run
    # WHY the temporary directory: rv resolves the project from the working
    # directory, exactly as the original's Push-Location made it do.
    with chdir(project_dir):
        if lockfile.is_file():
            _sync(call, (binary, "sync", "--locked"), verb="rv sync --locked")
        else:
            _sync(call, (binary, "sync"), verb="rv sync")
            _emit(f"generated {lockfile}; commit it", Level.NOTICE)
    if not lockfile.is_file():
        _fail(f"rv sync completed but rv.lock is still missing: {lockfile}")
    if lockfile.stat().st_size == 0:
        _fail(f"rv.lock is empty: {lockfile}")
    _emit(f"synced rv packages for {project_dir}")


def _library_dir() -> Path:
    """Return rv's package library, defaulting it below the USER root.

    A blank ``RV_LIBRARY_DIR`` takes the USER-root default and publishes it, so
    the child inherits the same library the original exported into its own
    environment.
    """
    declared = os.environ.get(_LIBRARY_ENV, "")
    if declared.strip():
        library = Path(declared)
    else:
        library = roots.user_root(current_host()).joinpath(*_LIBRARY)
        os.environ[_LIBRARY_ENV] = str(library)
    library.mkdir(parents=True, exist_ok=True)
    return library


def _sync(
    run: Callable[[Sequence[str]], int], argv: tuple[str, ...], *, verb: str
) -> None:
    """Run one rv sync and fail with ``verb`` named when it exits non-zero."""
    status = run(argv)
    if status != 0:
        _fail(f"{verb} exited {status}")


def _run(argv: Sequence[str]) -> int:
    """Run one rv command in the inherited environment and answer its status."""
    return process.run(argv, check=False).returncode


def _fail(message: str) -> None:
    """Report ``message`` on stderr and raise it.

    The original reported under the command name and then threw the bare
    message, so the raised text carries no prefix.
    """
    _emit(message, Level.ERROR)
    raise RvPackagesError(message)


def _emit(message: str, level: Level | None = None) -> None:
    """Write one console line under this module's command name."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

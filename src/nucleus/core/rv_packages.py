"""Sync rv packages from a committed lockfile on Windows.

The logic lives here and each host keeps only its front door. An absent manifest
is a no-op, a present manifest without rv is a hard error, and an absent
lockfile is generated and reported as needing a commit. A present lockfile is
synced with ``--locked``, so drift fails the apply instead of quietly rewriting
the pin. Activation hands the step the flake's read-only store snapshot, so
``rv_packages_live`` resolves the checkout from the declared root and the sync
never writes into the store.

WHY rv at all: the step runs only on Windows. Windows pre-installs R libraries
through rv while POSIX takes R, its libraries, and their packages from the Nix R
wrapper, so POSIX activation never invokes this sync. A committed ``rv.lock``
keeps a Windows sync deterministic, and while it is absent the sync writes one
and reports it for the next commit.
"""

import os
import shutil
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from contextlib import chdir
from pathlib import Path
from typing import NoReturn

from nucleus.core import output, repo, roots, stream
from nucleus.core.output import Level
from nucleus.core.platform_ import current_host

"""Public API of this module."""
__all__ = (
    "RvPackagesError",
    "declared_packages",
    "locked_packages",
    "rv_packages",
    "rv_packages_live",
)

"""The command name every line reports under."""
_COMMAND = "rv-packages"

"""The rv project's directory, relative to the repository root."""
_PROJECT_DIR = Path("src", "lockfiles")

"""The manifest whose presence selects the project."""
_MANIFEST = "rproject.toml"

"""The lockfile the sync writes, and the one it is pinned to when present."""
_LOCKFILE = "rv.lock"

"""The failure for a manifest whose dependencies key is absent or not strings."""
_NO_DECLARED_DEPENDENCIES = "the rv manifest declares no dependencies list of strings"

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
    report: stream.Report | None = None,
    stage: str = "rebuild",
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
    project_dir = _project(repo_root)
    manifest = project_dir / _MANIFEST
    if not manifest.is_file():
        _emit(f"no rv manifest at {manifest}, skipping")
        return
    binary = rv_exe.strip() or shutil.which("rv") or ""
    if not binary or not Path(binary).is_file():
        _fail(f"rv binary not found: {binary}")
    lockfile = project_dir / _LOCKFILE
    _library_dir()
    call = (lambda argv: _run(argv, report=report, stage=stage)) if run is None else run
    # WHY the temporary directory: rv resolves the project from the working
    # directory, so the child must run inside the project directory.
    with chdir(project_dir):
        if lockfile.is_file():
            _sync(call, (binary, "sync", "--locked"), verb="rv sync --locked")
        else:
            _sync(call, (binary, "sync"), verb="rv sync")
            _emit(f"generated {lockfile}, commit it", Level.NOTICE)
    if not lockfile.is_file():
        _fail(f"rv sync completed but rv.lock is still missing: {lockfile}")
    if lockfile.stat().st_size == 0:
        _fail(f"rv.lock is empty: {lockfile}")
    _emit(f"synced rv packages for {project_dir}")


def rv_packages_live(
    repo_root: Path,
    *,
    enabled: bool,
    rv_exe: str = "",
    run: Callable[[Sequence[str]], int] | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Sync the rv project of the live checkout, whatever root activation passes.

    WHY the checkout: activation hands this step the flake's ``repoRoot``, a
    read-only store snapshot, while the sync writes its lockfile into the
    project, so the live root is resolved here rather than by each front door.
    ``repo_root`` is load-bearing: it is the declared root, and
    ``repo.live_root`` takes it as the input to its resolution.

    Raises:
        RvPackagesError: When the checkout cannot be resolved, rv is missing, the
            sync fails, or it leaves no usable lockfile behind.
    """
    try:
        checkout = repo.live_root(repo_root)
    except repo.RepositoryError as cause:
        # WHY translated: an unresolvable checkout is this step's own failure, so
        # it must report one labelled line rather than escape as a traceback.
        _fail(str(cause))
    rv_packages(
        checkout,
        enabled=enabled,
        rv_exe=rv_exe,
        run=run,
        report=report,
        stage=stage,
    )


def declared_packages(repo_root: Path) -> tuple[str, ...]:
    """Return the rv packages the manifest below ``repo_root`` declares.

    The packages keep the manifest's order, so a report names them as the
    declaration does.

    Raises:
        RvPackagesError: When the manifest is absent, cannot be read, is not valid
            TOML, or declares no dependencies list of strings.
    """
    document = _toml(_project(repo_root) / _MANIFEST, "rv manifest")
    section = document.get("project")
    entries = section.get("dependencies") if isinstance(section, Mapping) else None
    if not isinstance(entries, list):
        raise RvPackagesError(_NO_DECLARED_DEPENDENCIES)
    names: list[str] = []
    for entry in entries:
        if not isinstance(entry, str):
            raise RvPackagesError(_NO_DECLARED_DEPENDENCIES)
        names.append(entry)
    return tuple(names)


def locked_packages(repo_root: Path) -> tuple[str, ...]:
    """Return the package names the rv lockfile below ``repo_root`` pins.

    The names keep the lockfile's order.

    Raises:
        RvPackagesError: When the lockfile is absent, cannot be read, is not valid
            TOML, declares no packages list, or holds a package row with no name.
    """
    document = _toml(_project(repo_root) / _LOCKFILE, "rv lockfile")
    rows = document.get("packages")
    if not isinstance(rows, list):
        raise RvPackagesError("the rv lockfile declares no packages list")
    names: list[str] = []
    for row in rows:
        name = row.get("name") if isinstance(row, Mapping) else None
        if not isinstance(name, str):
            raise RvPackagesError("the rv lockfile holds a package row with no name")
        names.append(name)
    return tuple(names)


def _project(repo_root: Path) -> Path:
    """Return the rv project directory below ``repo_root``."""
    return repo_root.joinpath(*_PROJECT_DIR.parts)


def _toml(path: Path, subject: str) -> Mapping[str, object]:
    """Read ``path`` as a TOML table, naming ``subject`` in every failure.

    Raises:
        RvPackagesError: When the file is absent, cannot be read, or is not TOML.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as cause:
        raise RvPackagesError(f"{subject} not found") from cause
    except OSError as cause:
        raise RvPackagesError(f"{subject} cannot be read: {cause}") from cause
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as cause:
        raise RvPackagesError(f"{subject} is not valid TOML: {cause}") from cause


def _library_dir() -> Path:
    """Return rv's package library, defaulting it below the USER root.

    A blank ``RV_LIBRARY_DIR`` takes the USER-root default and publishes it in
    the environment, so the child inherits the library the module resolved.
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


def _run(
    argv: Sequence[str], *, report: stream.Report | None = None, stage: str = "rebuild"
) -> int:
    """Run one rv command live in the inherited environment and answer its status."""
    return stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    ).returncode


def _fail(message: str) -> NoReturn:
    """Report ``message`` on stderr and raise it.

    The console line reports under the command name and the raised text
    carries the bare message.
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

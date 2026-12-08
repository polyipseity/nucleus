"""CamillaDSP and camillagui-backend provisioning from their prebuilt releases.

Two PowerShell functions become one module: ``Invoke-CamillaDSPSetup`` installs
or updates ``camilladsp.exe`` and ``Invoke-CamillaGUISetup`` unpacks the
``camillagui_backend`` bundle, both below ``%USERPROFILE%\\.local\\bin``.

A direct release download is the only source, because WinGet, Scoop, and
cargo-binstall carry neither package. The version comes from
``src/lockfiles/lockfile.json``. The accepted input, the console lines, and the
failure texts are the originals': a failed download or extraction reports on
stderr and returns, since the service sync that follows names the missing binary
again.
"""

import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import cast

from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("install_dsp", "install_gui")

"""The command label the CamillaDSP lines carry."""
_DSP_COMMAND = "camilladsp-setup"

"""The command label the camillagui-backend lines carry."""
_GUI_COMMAND = "camillagui-backend-setup"

"""The lockfile key naming the CamillaDSP pin."""
_DSP_PIN = "camilladsp"

"""The lockfile key naming the camillagui-backend pin."""
_GUI_PIN = "camillagui-backend"

"""The version used while the lockfile pins neither, as the original defaulted."""
_DSP_FALLBACK_VERSION = "4.1.3"

"""The version used while the lockfile pins neither, as the original defaulted."""
_GUI_FALLBACK_VERSION = "4.1.0"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The CamillaDSP executable's name, in the archive and on disk."""
_DSP_BINARY = "camilladsp.exe"

"""The camillagui-backend executable's name, in the bundle and on disk."""
_GUI_BINARY = "camillagui_backend.exe"

"""The CamillaDSP release asset, whose name is the same in every version."""
_DSP_ARCHIVE = "camilladsp-windows-amd64.zip"

"""The camillagui-backend release asset, whose name is the same in every version."""
_GUI_ARCHIVE = "bundle_windows_amd64.zip"

"""The CamillaDSP release download URL, with the pin in ``version``."""
_DSP_URL = (
    "https://github.com/HEnquist/camilladsp/releases/download/v{version}/"
    f"{_DSP_ARCHIVE}"
)

"""The camillagui-backend release download URL, with the pin in ``version``."""
_GUI_URL = (
    "https://github.com/HEnquist/camillagui-backend/releases/download/v{version}/"
    f"{_GUI_ARCHIVE}"
)

"""The scratch directory name CamillaDSP downloads below the temporary directory."""
_DSP_SCRATCH = "camilladsp-setup"

"""The scratch directory name camillagui-backend downloads below it."""
_GUI_SCRATCH = "camillagui-backend-setup"

"""The saved CamillaDSP archive's name inside the scratch directory."""
_DSP_ZIP = "camilladsp.zip"

"""The saved camillagui-backend archive's name inside the scratch directory."""
_GUI_ZIP = "camillagui-backend.zip"

"""The bundle directory the camillagui-backend archive holds every file under."""
_GUI_MEMBER = "camillagui_backend"

"""The repository config the CamillaDSP symlink points at, below the repository root."""
_DSP_CONFIG_SOURCE = (
    "src",
    "modules",
    "configs",
    "camilladsp",
    "configs",
    "Windows",
    "config.yml",
)

"""The repository config the camillagui-backend symlink points at."""
# check-suppress:config-method: method 1 (writable symlink)
_GUI_CONFIG_SOURCE = (
    "src",
    "modules",
    "configs",
    "camillagui-backend",
    "config-Windows.yml",
)

"""The version line CamillaDSP prints for ``--version``."""
_VERSION_PATTERN = re.compile(r"CamillaDSP (\S+)", re.IGNORECASE)


def install_dsp(*, repo_root: Path) -> None:
    """Install or update the CamillaDSP prebuilt binary for Windows.

    The binary already reporting the pinned version is reported and left alone,
    so a second apply run on a converged host downloads nothing. The binary
    lands at ``~/.local/bin/camilladsp.exe`` and the config at
    ``~/.config/camilladsp/configs/config.yml`` links back to the repository
    file.

    A failed download, a missing archive member, and a missing extraction each
    report on stderr and return, as the original's non-terminating
    ``Write-NucleusError`` did.
    """
    profile = Path.home()
    install_dir = profile / ".local" / "bin"
    binary_path = install_dir / _DSP_BINARY
    desired_version = _pinned_version(repo_root, _DSP_PIN, _DSP_FALLBACK_VERSION)

    if _reported_version(binary_path) == desired_version:
        _emit(_DSP_COMMAND, f"v{desired_version} already installed — skipping", None)
        return

    zip_url = _DSP_URL.format(version=desired_version)
    scratch = _temporary_directory() / _DSP_SCRATCH
    try:
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir(parents=True)
        archive = scratch / _DSP_ZIP

        _emit(
            _DSP_COMMAND, f"downloading v{desired_version} from GitHub releases", None
        )
        _download(zip_url, archive)
        if not archive.is_file():
            _emit(_DSP_COMMAND, f"download failed from {zip_url}", Level.ERROR)
            return

        _emit(_DSP_COMMAND, f"extracting {_DSP_BINARY}", None)
        install_dir.mkdir(parents=True, exist_ok=True)
        if not _extract_file(archive, _DSP_BINARY, binary_path):
            _emit(
                _DSP_COMMAND,
                f"{_DSP_BINARY} not found in downloaded zip",
                Level.ERROR,
            )
            return
        if not binary_path.is_file():
            _emit(
                _DSP_COMMAND,
                f"extraction failed — {binary_path} not found",
                Level.ERROR,
            )
            return
        _emit(_DSP_COMMAND, f"v{desired_version} installed to {binary_path}", None)

        config_path = profile / ".config" / "camilladsp" / "configs" / "config.yml"
        _link_config(repo_root.joinpath(*_DSP_CONFIG_SOURCE), config_path)
        _emit(_DSP_COMMAND, f"symlinked config to {config_path}", None)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)


def install_gui(*, repo_root: Path) -> None:
    """Install or update the camillagui-backend prebuilt bundle for Windows.

    An installed bundle is reported and left alone without consulting its
    version, exactly as the original's existence check did. The bundle unpacks
    into ``~/.local/bin/camillagui_backend`` and the config at
    ``~/.config/camillagui-backend/config.yml`` links back to the repository
    file.

    A failed download and a missing extraction each report on stderr and return,
    as the original's non-terminating ``Write-NucleusError`` did.
    """
    profile = Path.home()
    install_dir = profile / ".local" / "bin" / _GUI_MEMBER
    binary_path = install_dir / _GUI_BINARY
    desired_version = _pinned_version(repo_root, _GUI_PIN, _GUI_FALLBACK_VERSION)

    if binary_path.is_file():
        _emit(_GUI_COMMAND, f"v{desired_version} already installed — skipping", None)
        return

    zip_url = _GUI_URL.format(version=desired_version)
    scratch = _temporary_directory() / _GUI_SCRATCH
    try:
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir(parents=True)
        archive = scratch / _GUI_ZIP

        _emit(
            _GUI_COMMAND, f"downloading v{desired_version} from GitHub releases", None
        )
        _download(zip_url, archive)
        if not archive.is_file():
            _emit(_GUI_COMMAND, f"download failed from {zip_url}", Level.ERROR)
            return

        _emit(_GUI_COMMAND, f"extracting to {install_dir}", None)
        install_dir.parent.mkdir(parents=True, exist_ok=True)
        _extract_tree(archive, _GUI_MEMBER, install_dir)
        if not binary_path.is_file():
            _emit(
                _GUI_COMMAND,
                f"extraction failed — {binary_path} not found",
                Level.ERROR,
            )
            return
        _emit(_GUI_COMMAND, f"v{desired_version} installed to {install_dir}", None)

        config_path = profile / ".config" / "camillagui-backend" / "config.yml"
        _link_config(repo_root.joinpath(*_GUI_CONFIG_SOURCE), config_path)
        _emit(_GUI_COMMAND, f"symlinked config to {config_path}", None)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)


def _pinned_version(repo_root: Path, name: str, fallback: str) -> str:
    """Return the version ``lockfile.json`` pins for ``name``, without its ``v``.

    A lockfile that is absent, or whose entry is not a string, answers
    ``fallback``, as the original's type test did. Malformed JSON raises, which is
    what ``ConvertFrom-Json`` did under the caller's error preference.
    """
    lockfile_path = repo_root / _LOCKFILE
    pin: object = None
    if lockfile_path.is_file():
        document = jsonio.read(lockfile_path)
        if isinstance(document, Mapping):
            pin = cast("Mapping[str, JSON]", document).get(name)
    return (pin if isinstance(pin, str) else fallback).lstrip("v")


def _reported_version(binary_path: Path) -> str | None:
    """Return the version ``binary_path`` reports, or ``None`` when it reports none.

    A non-zero exit, unparseable output, and an ``OSError`` at spawn all mean the
    binary is not usable at the pin, which is what the original's caught failure
    and its ``$LASTEXITCODE`` test concluded: reinstall.
    """
    if not binary_path.is_file():
        return None
    try:
        completed = process.run((str(binary_path), "--version"), check=False)
    except OSError:
        return None
    if not completed.ok:
        return None
    matched = _VERSION_PATTERN.search(completed.stdout)
    return matched.group(1) if matched else None


def _download(url: str, archive: Path) -> None:
    """Save the release archive at ``url`` to ``archive``, leaving a failure absent.

    A failed request writes nothing and reports nothing, because the caller's
    file check is the original's ``-ErrorAction SilentlyContinue`` plus
    ``Test-Path`` guard.
    """
    # WHY: fetching the release asset is the only network side effect of this
    # module, so it stays behind this one function.
    try:
        with urllib.request.urlopen(url) as response:  # noqa: S310 - fixed https release URL
            payload = response.read()
    except OSError:
        return
    archive.write_bytes(payload)


def _extract_file(archive: Path, member_name: str, target: Path) -> bool:
    """Extract the archive member named ``member_name`` onto ``target``.

    ``True`` means the archive carried it.
    """
    # WHY: this writes a Windows executable below %USERPROFILE%\.local\bin, a
    # tree only a Windows host has; the caller keeps the original's separate
    # report for an archive that does not carry the member.
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            if entry.filename.endswith("/"):
                continue
            if PurePosixPath(entry.filename).name != member_name:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry) as source, target.open("wb") as sink:
                shutil.copyfileobj(source, sink)
            return True
    return False


def _extract_tree(archive: Path, prefix: str, target_dir: Path) -> None:
    """Replace ``target_dir`` with every archive member below ``prefix``.

    The old install is dropped first, so no stale file survives a version bump.
    """
    # WHY: this writes the Windows bundle below %USERPROFILE%\.local\bin, a tree
    # only a Windows host has, so the write stays behind this one function.
    marker = f"{prefix}/"
    with zipfile.ZipFile(archive) as bundle:
        if target_dir.exists():
            shutil.rmtree(target_dir)
        for entry in bundle.infolist():
            if not entry.filename.startswith(marker):
                continue
            if entry.filename.endswith("/"):
                continue
            destination = target_dir / entry.filename[len(marker) :]
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry) as source, destination.open("wb") as sink:
                shutil.copyfileobj(source, sink)


def _link_config(source: Path, target: Path) -> None:
    """Point ``target`` at the repository config file ``source``.

    The writable-symlink method is the deployment priority's first choice, so the
    app writes straight back into the checkout.
    """
    # WHY: creating a symlink needs Developer Mode, which only the Windows host
    # enables, so the link stays behind this one function.
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        # WHY no directory case: the original's bare ``Remove-Item -Force`` refused
        # a non-empty directory, so a stray directory there stays a hard error.
        target.unlink()
    target.symlink_to(source)


def _temporary_directory() -> Path:
    """Return the directory the scratch tree is created below, as ``$env:TEMP`` was."""
    return Path(tempfile.gettempdir())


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

"""Resolve the Windows 11 installer from an explicit path, the cache, or the network.

Precedence: ``--windows-iso`` wins, then the cached ``installer.iso``, then a
non-null ``Windows.isoUrl`` over ``curl``, and finally Mido on POSIX or Fido on
Windows with a POSIX fallback from Mido to Fido.
"""

import platform
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import process, stream
from nucleus.core.identity import VM
from nucleus_vm import console, context, manifest
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("mido_patch_path", "mido_script_path", "resolve", "windows_iso_url")

"""The cached Windows installer file name under the Windows type source."""
_WINDOWS_ISO = "installer.iso"

"""The vendor Mido script relative to the checkout root."""
_VENDOR_MIDO = Path("vendor", "qvm-create-windows-qube", "windows", "isos", "mido.sh")

"""The vendor Fido script relative to the checkout root."""
_VENDOR_FIDO = Path("vendor", "Fido", "Fido.ps1")

"""The shipped Mido patch relative to ``src/nucleus_vm``."""
_MIDO_PATCH = Path("Windows", "patches", "mido-iso-link.patch")

"""The Mido media name for Windows 11 x64."""
_MIDO_MEDIA = "win11x64"

"""The ISO file name Mido writes for Windows 11 x64."""
_MIDO_ISO = "win11x64.iso"

"""The Fido Windows version argument."""
_FIDO_WINDOWS = "Windows 11"

"""The Fido language argument."""
_FIDO_LANGUAGE = "English (United States)"

"""The Fido architecture argument."""
_FIDO_ARCH = "x64"

"""The label every VM child line carries."""
_LABEL = VM.name


def windows_iso_url(vm: manifest.Vm) -> str | None:
    """Return the manifest ``Windows.isoUrl``, or ``None`` when absent.

    An empty string counts as absent, so ``url`` refuses it like null.

    Raises:
        VmError: When the entry has no ``Windows`` block or the URL has an
            unsupported type.
    """
    block = vm.block
    if block is None:
        raise console.VmError(f"{vm.id} has no Windows configuration block")
    value = block.get("isoUrl")
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    raise console.VmError(f"{vm.id}.Windows.isoUrl must be a string or null")


def mido_script_path(repo_root: Path, options: Options) -> Path:
    """Return the configured Mido script or the vendor script in ``repo_root``."""
    if options.mido_script:
        return Path(options.mido_script)
    return repo_root / _VENDOR_MIDO


def mido_patch_path(vms_dir: Path, options: Options) -> Path:
    """Return the configured Mido patch or the shipped patch under ``vms_dir``."""
    if options.mido_patch_file:
        return Path(options.mido_patch_file)
    return vms_dir / _MIDO_PATCH


def resolve(
    resolved: context.Context,
    options: Options,
    vm: manifest.Vm,
    type_src: Path,
) -> Path | None:
    """Return the Windows installer for a build, or ``None`` for a dry run.

    ``--windows-iso`` wins and must be an existing regular file. A cached
    ``installer.iso`` is reused next. A non-null ``Windows.isoUrl`` downloads
    directly for source ``url`` or ``auto``; with no URL, POSIX tries Mido then
    Fido while Windows uses Fido.

    Raises:
        VmError: When the explicit path is not a regular file, ``url`` has no
            URL, or no backend can resolve the installer.
    """
    if options.windows_iso:
        explicit = Path(options.windows_iso)
        if not explicit.is_file():
            raise console.VmError(
                f"--windows-iso requires an existing regular file: {explicit}"
            )
        console.say(f"using Windows installer: {explicit}")
        return explicit
    cached = type_src / _WINDOWS_ISO
    if cached.is_file():
        console.say(f"using cached Windows installer: {cached}")
        return cached
    source = options.windows_iso_source
    if source not in ("auto", "url", "mido"):
        raise console.VmError(
            f"invalid --windows-iso-source value: {source}, "
            "expected one of: auto, url, mido"
        )
    url = windows_iso_url(vm)
    if source == "url":
        if url is None:
            raise console.VmError(
                "--windows-iso-source url requires a non-null Windows.isoUrl, "
                "set Windows.isoUrl in VMs.json or pass --windows-iso PATH"
            )
        return _download_installer(cached, url, options)
    if source == "auto" and url is not None:
        return _download_installer(cached, url, options)
    return _resolve_backend(resolved, options, vm, cached)


def _resolve_backend(
    resolved: context.Context,
    options: Options,
    vm: manifest.Vm,
    cached: Path,
) -> Path | None:
    """Resolve the installer through Mido or Fido according to the host."""
    mido_path = mido_script_path(resolved.repo_root, options)
    fido_path = resolved.repo_root / _VENDOR_FIDO
    if platform.system() == "Windows":
        if not fido_path.is_file():
            raise console.VmError(
                "--windows-iso PATH is required when Windows.isoUrl is null and "
                f"Fido is unavailable at {fido_path}"
            )
        if options.dry_run:
            console.dry_run(f"resolve Windows installer URL via Fido {fido_path}")
            return None
        return _download_fido(fido_path, vm, cached, options)
    if mido_path.is_file():
        if options.dry_run:
            patch_path = mido_patch_path(resolved.vms_dir, options)
            console.dry_run(
                f"patch temporary copy of {mido_path} with {patch_path}, run "
                f"sh mido.sh {_MIDO_MEDIA}, and fall back to {fido_path} on failure"
            )
            return None
        try:
            return _download_mido(resolved, options, mido_path, cached)
        except console.VmError as failure:
            if not fido_path.is_file():
                raise
            console.warn(f"Mido failed: {failure}, falling back to Fido")
    else:
        if not fido_path.is_file():
            raise console.VmError(
                "--windows-iso PATH is required when Windows.isoUrl is null and "
                f"no Mido or Fido backend is available: {mido_path}, {fido_path}"
            )
        console.warn(f"Mido script not found at {mido_path}, falling back to Fido")
    if options.dry_run:
        console.dry_run(f"resolve Windows installer URL via Fido {fido_path}")
        return None
    return _download_fido(fido_path, vm, cached, options)


def _download_fido(
    fido_path: Path,
    vm: manifest.Vm,
    cached: Path,
    options: Options,
) -> Path | None:
    """Ask Fido for the download URL and fetch it over curl."""
    edition = _windows_edition(vm)
    console.say(f"resolving Windows installer URL via Fido, {fido_path}...")
    completed = _probe(
        [
            process.executable("pwsh"),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(fido_path),
            "-Win",
            _FIDO_WINDOWS,
            "-Rel",
            "Latest",
            "-Ed",
            edition,
            "-Lang",
            _FIDO_LANGUAGE,
            "-Arch",
            _FIDO_ARCH,
            "-GetUrl",
        ]
    )
    if not completed.ok:
        raise console.VmError(
            f"Fido failed, exit {completed.returncode}: {_failure_detail(completed)}"
        )
    url = _fido_url(completed)
    return _download_installer(cached, url, options)


def _fido_url(completed: process.Completed) -> str:
    """Return the download URL Fido printed, or fail naming the output."""
    for line in completed.stdout.splitlines():
        candidate = line.strip().removeprefix("\ufeff")
        if candidate.startswith(("https://", "http://")):
            return candidate
    raise console.VmError(
        f"Fido returned no download URL: {_failure_detail(completed)}"
    )


def _download_mido(
    resolved: context.Context,
    options: Options,
    mido_path: Path,
    cached: Path,
) -> Path:
    """Run a patched temporary copy of Mido and cache its verified installer."""
    patch_path = mido_patch_path(resolved.vms_dir, options).absolute()
    if not patch_path.is_file():
        raise console.VmError(f"Mido patch file not found: {patch_path}")
    console.say(f"resolving Windows installer via Mido, {mido_path}...")
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        script = work / "mido.sh"
        shutil.copyfile(mido_path, script)
        patched = _run(
            ["patch", "-p0", "-i", str(patch_path), "mido.sh"],
            cwd=work,
        )
        if not patched.ok:
            raise console.VmError(
                f"failed to apply Mido patch {patch_path}: {_failure_detail(patched)}"
            )
        completed = _run(["sh", str(script), _MIDO_MEDIA], cwd=work)
        if not completed.ok:
            raise console.VmError(
                f"Mido failed, exit {completed.returncode}: "
                f"{_failure_detail(completed)}"
            )
        produced = work / _MIDO_ISO
        if not produced.is_file() or produced.stat().st_size <= 0:
            raise console.VmError(
                f"Mido did not produce a non-empty installer at {produced}"
            )
        cached.parent.mkdir(parents=True, exist_ok=True)
        staged = cached.with_name(f"{cached.name}.part")
        staged.unlink(missing_ok=True)
        shutil.copyfile(produced, staged)
        staged.replace(cached)
    console.say(f"Windows installer ready: {cached}")
    return cached


def _download_installer(cached: Path, url: str, options: Options) -> Path | None:
    """Download ``url`` over curl with retries, then cache the verified file."""
    console.say(f"downloading Windows installer from {url}...")
    if options.dry_run:
        console.dry_run(f"curl -fL -o {cached} {url}")
        return None
    if options.windows_iso_retries < 0:
        raise console.VmError(
            f"invalid --windows-iso-retries value: {options.windows_iso_retries}, "
            "expected a non-negative integer"
        )
    attempts = options.windows_iso_retries + 1
    cached.parent.mkdir(parents=True, exist_ok=True)
    staged = cached.with_name(f"{cached.name}.part")
    detail = ""
    for _attempt in range(1, attempts + 1):
        staged.unlink(missing_ok=True)
        completed = _run(["curl", "-fL", "-o", str(staged), url])
        if completed.ok and staged.is_file() and staged.stat().st_size > 0:
            staged.replace(cached)
            console.say(f"Windows installer ready: {cached}")
            return cached
        if completed.ok:
            detail = "curl did not write a non-empty installer"
        else:
            detail = _failure_detail(completed)
        staged.unlink(missing_ok=True)
    word = "attempt" if attempts == 1 else "attempts"
    raise console.VmError(
        f"failed to download Windows installer from {url} after {attempts} "
        f"{word}: {detail}"
    )


def _run(argv: Sequence[str], *, cwd: Path | None = None) -> process.Completed:
    """Run ``argv`` without raising on a non-zero status.

    Output stays live because these builders and downloads print their own
    progress.
    """
    try:
        return stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_LABEL,
            cwd=cwd,
            check=False,
        )
    except OSError as error:
        raise console.VmError(f"failed to run {argv[0]}: {error}") from error


def _probe(argv: Sequence[str]) -> process.Completed:
    """Run one machine-read command with its output hidden."""
    try:
        return stream.run(
            argv,
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=_LABEL,
            check=False,
        )
    except OSError as error:
        raise console.VmError(f"failed to run {argv[0]}: {error}") from error


def _failure_detail(completed: process.Completed) -> str:
    """Return the child's error text or its exit status when both streams are empty."""
    detail = completed.stderr.strip() or completed.stdout.strip()
    if detail:
        return detail
    return f"{completed.argv[0]} exited with status {completed.returncode}"


def _windows_edition(vm: manifest.Vm) -> str:
    """Return the manifest ``Windows.edition`` for Fido.

    Raises:
        VmError: When the entry has no Windows edition.
    """
    block = vm.block
    if block is None:
        raise console.VmError(f"{vm.id} has no Windows configuration block")
    value = block.get("edition")
    if not isinstance(value, str) or not value:
        raise console.VmError(f"{vm.id}.Windows.edition must be a non-empty string")
    return value

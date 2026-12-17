"""The Windows bootstrap flow: winget pins, GnuPG, uv, and the apply handoff.

This is the port of ``scripts/bootstrap.ps1``. The PowerShell script supplied
the Windows install mappings, the direct GnuPG installer workaround, the uv
tool route, the module and harness-venv setup, and the ``GITHUB_PATH``
propagation; the order and the messages stay the script's.
"""

import base64
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
from collections.abc import Mapping
from pathlib import Path

from nucleus.core import process, stream
from nucleus_bootstrap import console, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options
from nucleus_windows import pwsh_module_removal
from nucleus_windows.setup_harness_python import (
    HarnessPythonSetupError,
    setup_harness_python,
)

"""Public API of this module."""
__all__ = (
    "CHECK_WINGET_IDS",
    "PROVISION_WINGET_IDS",
    "install_gnupg",
    "install_winget_tool",
    "run",
)

"""The WinGet id of every PROVISION tool that has one."""
PROVISION_WINGET_IDS: dict[str, str] = {
    "7zip": "7zip.7zip",
    "bun": "Oven-sh.Bun",
    "dsc": "Microsoft.DSC",
    "packer": "Hashicorp.Packer",
    "sops": "SecretsOPerationS.SOPS",
}

"""The WinGet id of every CHECK-ONLY tool that has one."""
CHECK_WINGET_IDS: dict[str, str] = {
    "actionlint": "rhysd.actionlint",
    "pinact": "suzuki-shunsuke.pinact",
    "shfmt": "mvdan.shfmt",
    "taplo": "tamasfe.taplo",
    "yq": "MikeFarah.yq",
    "zizmor": "zizmor.zizmor",
}

"""The CHECK-ONLY tools that come from ``uv tool install`` instead of WinGet."""
UV_TOOLS: frozenset[str] = frozenset({"check-jsonschema", "yamllint"})

"""The tool that is POSIX-only and only carries a shared pin on Windows."""
_POSIX_ONLY = {
    "ssh-to-age": "ssh-to-age is POSIX-only; Windows apply uses the PowerShell converter.",
    "treefmt": "treefmt is POSIX-only; Windows checks do not use it.",
}

"""The WinGet exit code meaning the package is already present and current.

WHY unsigned: Windows reports a child's exit status as a 32-bit ``DWORD``, and
``subprocess`` converts it with ``PyLong_FromUnsignedLong``, so this code is
observed as 2316632107. The same 32 bits written as a signed integer are
-1978335189.
"""
_WINGET_NO_APPLICABLE_UPGRADE = 0x8A15002B

"""The mask that keeps an exit status inside the 32 bits Windows reports."""
_EXIT_STATUS_BITS = 0xFFFFFFFF

"""The safety net for an install that hangs on a resident child process."""
_WINGET_TIMEOUT_SECONDS = 300

"""The elevated step that lands the payload and extends the machine ``Path``.

WHY elevated: ``%ProgramFiles%`` and the machine ``Path`` are machine state, and
this is the step the NSIS installer used to perform for itself. The script reads
its arguments from the environment so no path has to survive a second quoting
layer.
"""
_GNUPG_ELEVATED_STEP = (
    "$ErrorActionPreference = 'Stop'\n"
    "New-Item -ItemType Directory -Force -Path $env:NUCLEUS_GPG_DIR | Out-Null\n"
    "Copy-Item -Path (Join-Path $env:NUCLEUS_GPG_STAGE '*') "
    "-Destination $env:NUCLEUS_GPG_DIR -Recurse -Force\n"
    "$path = [Environment]::GetEnvironmentVariable('Path', 'Machine')\n"
    "if (($path -split ';') -notcontains $env:NUCLEUS_GPG_BIN) {\n"
    "    [Environment]::SetEnvironmentVariable("
    "'Path', ($path.TrimEnd(';') + ';' + $env:NUCLEUS_GPG_BIN), 'Machine')\n"
    "}\n"
)

"""The launcher that runs :data:`_GNUPG_ELEVATED_STEP` and forwards its status."""
_GNUPG_ELEVATED_LAUNCH = (
    "$p = Start-Process -FilePath $env:NUCLEUS_ELEVATED_PWSH -Verb RunAs "
    "-Wait -PassThru -ArgumentList "
    "@('-NoProfile','-EncodedCommand',$env:NUCLEUS_ELEVATED_ENCODED); "
    "exit $p.ExitCode"
)

"""The driver that runs the Windows apply entry from the checkout's own package.

WHY the module call rather than ``nucleus apply``: the POSIX apply is a different
command, and asking it to converge a Windows host would fail on the first root it
resolves.
"""
_APPLY_DRIVER = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from nucleus import Invocation; "
    "from nucleus_windows.entry import main; "
    'raise SystemExit(main(Invocation("apply", tuple(sys.argv[2:]), '
    "frozenset(), {})))"
)


def run(root: Path, options: Options, pinned: versions.Versions) -> int:
    """Run the Windows bootstrap flow and return its exit status."""
    _require_command("winget", "winget is required but was not found in PATH.")
    _provision(root, pinned)
    _provision_modules(root)
    _refresh_path()
    venv = _harness_python_venv(root)
    _export_github_path(venv)
    if options.with_check_deps:
        _provision_check_tools(pinned)
    if options.apply:
        _hand_off(root, options)
        return 0
    console.say("Bootstrap complete. Re-run with -Apply to configure this host.")
    return 0


def install_winget_tool(identifier: str, version: str) -> None:
    """Install ``identifier`` at ``version``, or fall back to the latest release."""
    if version == "latest":
        _winget_install(identifier)
        return
    if _winget_install(identifier, version):
        return
    console.info(
        f"Requested version '{version}' for '{identifier}' not available. "
        "Falling back to latest."
    )
    _winget_install(identifier)


def install_gnupg(pinned: versions.Versions) -> None:
    """Install GnuPG from its pinned installer's payload, verified by the tool.

    WHY the payload and not the installer: the silent path has no way to skip a
    section, because NSIS itself parses only ``/S``, ``/NCRC``, and ``/D=``
    (``Source/exehead/Main.c``) and ``inst.nsi`` never reads ``$CMDLINE``. Its
    ``gpgex`` section registers the Explorer extension, raising a MessageBox
    that silent mode does not suppress, and the Add/Remove Programs entry is
    written only in a later section, so a silent run blocks after the files are
    laid down. 7-Zip reads the same payload out, and the layout below is the one
    ScoopInstaller/Main's ``gpg`` package uses for this same file and digest.
    """
    version = pinned.required("NUCLEUS_GNUPG_VERSION")
    date = pinned.required("NUCLEUS_GNUPG_INSTALLER_DATE")
    expected = pinned.required("NUCLEUS_GNUPG_INSTALLER_SHA256")
    install_dir = _program_files() / "GnuPG"
    gpg = install_dir / "bin" / "gpg.exe"
    if _reports_version(gpg, version):
        console.info(f"GnuPG {version} is already installed at {install_dir}.")
        return
    name = f"gnupg-w32-{version}_{date}.exe"
    url = f"https://gnupg.org/ftp/gcrypt/binary/{name}"
    with tempfile.TemporaryDirectory(prefix="gnupg-install-") as directory:
        installer = Path(directory) / name
        stage = Path(directory) / "payload"
        console.info(f"Downloading GnuPG {version} from {url}")
        _download(url, installer)
        actual = hashlib.sha256(installer.read_bytes()).hexdigest()
        if not versions.same_digest(expected, actual):
            console.error(
                f"GnuPG installer hash mismatch: expected {expected}, got {actual}"
            )
        console.info(f"Unpacking GnuPG {version} to {install_dir}")
        _unpack_installer(installer, stage)
        _install_payload(stage, install_dir)
    if not _reports_version(gpg, version):
        console.error(f"GnuPG {gpg} does not report version {version}")
    console.info(f"GnuPG {version} installed successfully at {install_dir}")


def _provision(root: Path, pinned: versions.Versions) -> None:
    """Install every PROVISION tool in the section's declared order."""
    seen: set[str] = set()
    for key in pinned.keys("windowsProvision"):
        tool = versions.tool_for_key(key)
        if tool in seen:
            continue
        seen.add(tool)
        if tool in PROVISION_WINGET_IDS:
            install_winget_tool(PROVISION_WINGET_IDS[tool], pinned.tool_version(tool))
        elif tool == "gnupg":
            install_gnupg(pinned)
        elif tool == "uv":
            _install_uv()
        elif tool in _POSIX_ONLY:
            console.info(_POSIX_ONLY[tool])
        else:
            console.error(
                f"PROVISION tool '{tool}' has no Windows install mapping in "
                "nucleus bootstrap"
            )


def _provision_check_tools(pinned: versions.Versions) -> None:
    """Install every CHECK-ONLY tool in the section's declared order."""
    for key in pinned.keys("windowsCheck"):
        tool = versions.tool_for_key(key)
        if tool in CHECK_WINGET_IDS:
            install_winget_tool(CHECK_WINGET_IDS[tool], pinned.tool_version(tool))
        elif tool in UV_TOOLS:
            _install_uv_tool(tool, pinned.tool_version(tool))
        else:
            console.error(
                f"CHECK-ONLY tool '{tool}' has no Windows install mapping in "
                "nucleus bootstrap"
            )


def _is_winget_no_applicable_upgrade(status: int) -> bool:
    """Return whether ``status`` is WinGet's no-applicable-upgrade code.

    WHY the mask: Windows reports the status as an unsigned 32-bit value and
    POSIX reports ``-N`` for signal ``N``, so one mask compares the bits both
    ways. The signed spelling of this code masks to the same value, and no
    signal number can produce it.
    """
    return (status & _EXIT_STATUS_BITS) == _WINGET_NO_APPLICABLE_UPGRADE


def _winget_install(identifier: str, version: str | None = None) -> bool:
    """Run one winget install, returning whether it failed at a withdrawn pin."""
    arguments = [
        "install",
        "--accept-package-agreements",
        "--accept-source-agreements",
        "--disable-interactivity",
        "--exact",
        "--id",
        identifier,
        "--silent",
        "--source",
        "winget",
    ]
    if version is not None:
        arguments.extend(("--version", version))
    try:
        completed = process.run(
            ("winget", *arguments),
            timeout=_WINGET_TIMEOUT_SECONDS,
            check=False,
        )
    except TimeoutError:
        console.error(
            f"winget install for '{identifier}' timed out after "
            f"{_WINGET_TIMEOUT_SECONDS} seconds"
        )
    _forward(completed)
    if completed.returncode == 0:
        return True
    if _is_winget_no_applicable_upgrade(completed.returncode):
        console.info(
            f"Package '{identifier}' is already installed at the requested "
            "version (or newer available version is not applicable)."
        )
        return True
    if version is None:
        console.error(
            f"Failed to install package '{identifier}' with winget. "
            f"Exit code: {completed.returncode}"
        )
    return False


def _install_uv() -> None:
    """Install uv when it is absent, from the official astral.sh script."""
    existing = shutil.which("uv")
    if existing is not None:
        console.info(f"uv is already available at {existing}")
        return
    console.info("Installing uv from astral.sh...")
    with tempfile.TemporaryDirectory(prefix="nucleus-uv-") as directory:
        installer = Path(directory) / "uv-install.ps1"
        _download("https://astral.sh/uv/install.ps1", installer)
        completed = process.run(
            (
                _pwsh(),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(installer),
                "-NoModifyPath",
            ),
            check=False,
        )
        _forward(completed)
        if not completed.ok:
            raise BootstrapError("", completed.returncode, reported=True)
    directory = Path.home() / ".local" / "bin"
    _prepend_path(directory)
    if shutil.which("uv") is None:
        console.error(
            f"uv installed but not found on PATH after refresh (expected at {directory})"
        )
    console.info(f"uv installed successfully at {directory}")


def _install_uv_tool(name: str, version: str) -> None:
    """Install a declared Python check tool with ``uv tool install``."""
    if shutil.which("uv") is None:
        console.error(f"uv is required to install {name}")
    spec = name if version == "latest" else f"{name}=={version}"
    completed = process.run(("uv", "tool", "install", spec), check=False)
    _forward(completed)
    if not completed.ok:
        console.error(
            f"failed to install {name} via 'uv tool install {spec}' "
            f"(exit {completed.returncode})"
        )


def _provision_modules(root: Path) -> None:
    """Converge every PowerShell module the checkout's lockfile pins."""
    try:
        pwsh_module_removal.invoke_powershell_module_setup(repo_root=root)
    except pwsh_module_removal.PwshModuleRemovalError as error:
        # the ported step reported each failure before raising this summary
        raise BootstrapError(str(error), reported=True) from error


def _refresh_path() -> None:
    """Add the machine and user registry ``Path`` values to this process's ``PATH``.

    WinGet writes PATH in the registry, invisible to this and child processes
    until the terminal restarts (winget-cli#549), so bootstrap still reads the
    registry directly. It used to *replace* the process ``PATH`` with those two
    values, which held only for the terminal the script was written for: a
    caller that contributes a directory outside the registry, such as GitHub
    Actions' tool cache, lost it. The values are therefore merged in instead:
    inherited entries keep their positions, and a registry entry that is not
    already present is appended.
    """
    completed = process.run(
        (
            _pwsh(),
            "-NoProfile",
            "-Command",
            (
                "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
                "[Environment]::GetEnvironmentVariable('Path','User')"
            ),
        ),
        check=False,
    )
    if not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)
    _merge_registry_path(completed.stdout.strip())
    _prepend_path(Path.home() / ".local" / "bin")


def _merge_registry_path(value: str) -> None:
    """Append every entry in ``value`` that ``PATH`` does not already carry.

    The inherited entries are left exactly as they were. Entries compare
    case-insensitively, because Windows paths do and WinGet writes values whose
    case need not match the inherited spelling. Empty registry entries are
    skipped, because a registry value can start or end with its list separator
    and an empty entry means the current directory. WHY the ``;`` and not
    ``os.pathsep``: a Windows registry ``Path`` is always ``;``-delimited, while
    ``os.pathsep`` is the running host's, which is a colon where these tests run.
    """
    inherited = os.environ.get("PATH", "")
    entries = inherited.split(os.pathsep) if inherited else []
    seen = {entry.casefold() for entry in entries if entry}
    for entry in value.split(";"):
        if not entry or entry.casefold() in seen:
            continue
        seen.add(entry.casefold())
        entries.append(entry)
    os.environ["PATH"] = os.pathsep.join(entries)


def _harness_python_venv(root: Path) -> Path:
    """Run the harness Python setup and return the venv's scripts directory."""
    try:
        venv = setup_harness_python(
            lockfile_path=root / "src" / "lockfiles" / "lockfile.json"
        )
    except HarnessPythonSetupError as error:
        # the ported step reported the line it failed on before raising
        raise BootstrapError(str(error), reported=True) from error
    return Path(venv.venv_scripts_dir)


def _export_github_path(venv: Path) -> None:
    """Append the directories CI needs in later steps to ``GITHUB_PATH``."""
    target = os.environ.get("GITHUB_PATH")
    if not bool(target):
        return
    local = Path(os.environ["LOCALAPPDATA"])
    candidates = (
        local / "Microsoft" / "WinGet" / "Links",
        local / "uv",
        Path.home() / ".local" / "bin",
    )
    with Path(target).open("a", encoding="utf-8") as stream:
        for candidate in candidates:
            if candidate.is_dir():
                stream.write(f"{candidate}\n")
        stream.write(f"{venv}\n")


def _hand_off(root: Path, options: Options) -> None:
    """Run the Windows apply flow with the script's defaulted arguments."""
    arguments = list(options.passthrough)
    if "--user" not in arguments:
        arguments += ["--user", _required_environment("USERNAME")]
    if not options.ai_sync:
        arguments.append("--no-ai-sync")
    if options.replica_sync:
        arguments.append("--replica-sync")
    console.info("Running apply flow")
    # WHY this interpreter: the bootstrap already runs the checkout's pinned
    # Python, so the apply needs no probe of its own. The driver runs this entry
    # rather than `nucleus apply`, because the POSIX apply is a different command
    # and asking it to converge a Windows host would fail on the first root it
    # resolves.
    completed = process.run(
        (sys.executable, "-c", _APPLY_DRIVER, str(root / "src"), *arguments),
        check=False,
    )
    _forward(completed)
    if not completed.ok:
        console.error(f"Apply exited with code {completed.returncode}.")


def _unpack_installer(installer: Path, stage: Path) -> None:
    """Unpack the pinned installer's payload into ``stage``, ready to be landed.

    The layout is the one the installer would have written and Scoop's ``gpg``
    package reproduces: the archive root holds ``bin`` and ``share``,
    ``$PLUGINSDIR`` is NSIS's own scratch directory, an empty ``bin/gpgconf.ctl``
    marks the tree portable (``common/homedir.c`` ``check_portable_app``) so gpg
    finds its siblings without the registry value the installer would have
    written, and ``gpg2.exe`` stays for callers that ask for it by that name.
    """
    stage.mkdir(parents=True)
    completed = process.run(
        (str(_seven_zip()), "x", "-y", f"-o{stage}", str(installer)),
        check=False,
    )
    _forward(completed)
    if not completed.ok:
        console.error(
            f"7-Zip could not unpack {installer.name} (exit {completed.returncode})"
        )
    plugins = stage / "$PLUGINSDIR"
    if plugins.is_dir():
        shutil.rmtree(plugins)
    binary = stage / "bin"
    (binary / "gpgconf.ctl").touch()
    shutil.copyfile(binary / "gpg.exe", binary / "gpg2.exe")


def _install_payload(stage: Path, install_dir: Path) -> None:
    """Copy the unpacked payload into ``install_dir`` and extend the machine ``Path``.

    WHY elevated: both are machine state, and the NSIS installer performed the
    same two writes for itself through its own elevation.
    """
    encoded = base64.b64encode(_GNUPG_ELEVATED_STEP.encode("utf-16-le")).decode("ascii")
    values: Mapping[str, str] = {
        "NUCLEUS_ELEVATED_ENCODED": encoded,
        "NUCLEUS_ELEVATED_PWSH": _pwsh(),
        "NUCLEUS_GPG_BIN": str(install_dir / "bin"),
        "NUCLEUS_GPG_DIR": str(install_dir),
        "NUCLEUS_GPG_STAGE": str(stage),
    }
    completed = process.run(
        (_pwsh(), "-NoProfile", "-Command", _GNUPG_ELEVATED_LAUNCH),
        env={**os.environ, **values},
        check=False,
    )
    _forward(completed)
    if not completed.ok:
        console.error(
            f"could not install the unpacked GnuPG payload into {install_dir} "
            f"(exit {completed.returncode})"
        )


def _seven_zip() -> Path:
    """Return the 7-Zip console program WinGet installs, or name the missing one."""
    seven_zip = _program_files() / "7-Zip" / "7z.exe"
    if not seven_zip.is_file():
        console.error(f"7-Zip is required to unpack GnuPG but {seven_zip} is missing")
    return seven_zip


def _reports_version(gpg: Path, version: str) -> bool:
    """Return whether the file ``gpg`` reports ``version`` on its first line."""
    if not gpg.is_file():
        return False
    completed = process.run((str(gpg), "--version"), check=False)
    first = completed.stdout.splitlines()[0] if completed.stdout else ""
    return version in first


def _download(url: str, destination: Path) -> None:
    """Download ``url`` to ``destination``."""
    try:
        urllib.request.urlretrieve(url, destination)
    except OSError as error:
        console.error(f"Failed to download {url}: {error}")


def _pwsh() -> str:
    """Return the PowerShell executable, or abandon the run naming it."""
    return _require_command("pwsh", "pwsh is required but was not found in PATH.")


def _require_command(name: str, message: str) -> str:
    """Return the resolved path of ``name``, or abandon the run with ``message``."""
    resolved = shutil.which(name)
    if resolved is None:
        console.error(message)
    return resolved


def _forward(completed: process.Completed) -> None:
    """Write a child's captured streams through, as an inherited child did."""
    stream.forward_text(sys.stdout, completed.stdout)
    stream.forward_text(sys.stderr, completed.stderr)


def _prepend_path(directory: Path) -> None:
    """Put ``directory`` first on ``PATH`` unless it is already there."""
    entry = str(directory)
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if entry not in entries:
        os.environ["PATH"] = os.pathsep.join([entry, *entries])


def _program_files() -> Path:
    """Return ``%ProgramFiles%`` or abandon the run when it is unset."""
    return Path(_required_environment("ProgramFiles"))


def _required_environment(name: str) -> str:
    """Return the non-empty environment variable ``name``."""
    value = os.environ.get(name)
    if not bool(value):
        console.error(f"{name} is not set")
    return value

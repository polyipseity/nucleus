"""The Windows bootstrap flow: winget pins, GnuPG, uv, and the apply handoff.

This is the port of ``scripts/bootstrap.ps1``. The PowerShell script supplied
the Windows install mappings, the direct GnuPG installer workaround, the uv
tool route, the module and harness-venv setup, and the ``GITHUB_PATH``
propagation; the order and the messages stay the script's.
"""

import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import TextIO

from nucleus.core import process
from nucleus_bootstrap import console, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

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
    "bun": "Oven-sh.Bun",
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

"""The WinGet exit code meaning the package is already present and current."""
_WINGET_NO_APPLICABLE_UPGRADE = -1978335189

"""The safety net for an install that hangs on a resident child process."""
_WINGET_TIMEOUT_SECONDS = 300

"""The GnuPG NSIS installer's timeout, matching the PowerShell script."""
_GNUPG_TIMEOUT_SECONDS = 420

"""The GnuPG daemon processes a headless installer can leave behind."""
_GNUPG_DAEMONS: tuple[str, ...] = (
    "dirmngr",
    "gpa",
    "gpg-agent",
    "gpg-connect-agent",
    "gpgme-w32spawn",
    "keyboxd",
    "launch-gpa",
    "scdaemon",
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

"""The probe that reports whether GnuPG registered in Add/Remove Programs."""
_GNUPG_REGISTERED_COMMAND = (
    "$keys = @('HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*', "
    "'HKLM:\\SOFTWARE\\Wow6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*', "
    "'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'); "
    "if (Get-ChildItem -Path $keys -ErrorAction SilentlyContinue | "
    "ForEach-Object { Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue } | "
    "Where-Object { $_.DisplayName -like 'GNU Privacy Guard*' }) { 'registered' }"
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
    """Install GnuPG from its NSIS installer, bypassing winget.

    ``winget --silent`` does not suppress the GpgEX ``regsvr32`` dialog on
    headless CI, and the NSIS installer blocks on a modal MessageBox. Success is
    therefore verified through the Add/Remove Programs entry, which ``inst.nsi``
    writes in its last hidden section, so the exit code alone is unreliable.
    """
    version = pinned.required("NUCLEUS_GNUPG_VERSION")
    date = pinned.required("NUCLEUS_GNUPG_INSTALLER_DATE")
    expected = pinned.required("NUCLEUS_GNUPG_INSTALLER_SHA256")
    install_dir = _program_files() / "GnuPG"
    gpg = install_dir / "gpg.exe"
    if gpg.is_file():
        completed = process.run((str(gpg), "--version"), check=False)
        first = completed.stdout.splitlines()[0] if completed.stdout else ""
        if version in first:
            console.info(f"GnuPG {version} is already installed at {install_dir}.")
            return
    name = f"gnupg-w32-{version}_{date}.exe"
    url = f"https://gnupg.org/ftp/gcrypt/binary/{name}"
    with tempfile.TemporaryDirectory(prefix="gnupg-install-") as directory:
        installer = Path(directory) / name
        console.info(f"Downloading GnuPG {version} from {url}")
        _download(url, installer)
        actual = hashlib.sha256(installer.read_bytes()).hexdigest()
        if actual != expected:
            console.error(
                f"GnuPG installer hash mismatch: expected {expected}, got {actual}"
            )
        console.info(f"Installing GnuPG {version} to {install_dir}")
        _run_installer(installer, install_dir)
    _stop_gnupg_daemons()
    if not _gnupg_registered():
        console.error(
            "GnuPG did not register in Add/Remove Programs after installation"
        )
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
    if completed.returncode == _WINGET_NO_APPLICABLE_UPGRADE:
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
    """Run the lockfile-pinned PowerShell module setup when it exists."""
    script = root / "src" / "platforms" / "Windows" / "modules" / "setup"
    setup = script / "Invoke-PowerShellModuleSetup.ps1"
    if not setup.is_file():
        return
    completed = process.run(
        (
            _pwsh(),
            "-NoProfile",
            "-Command",
            f". {_quote(str(setup))}; Invoke-PowerShellModuleSetup",
        ),
        check=False,
    )
    _forward(completed)
    if not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)


def _refresh_path() -> None:
    """Rebuild ``PATH`` from the machine and user registry values.

    WinGet writes PATH in the registry, invisible to this and child processes
    until the terminal restarts (winget-cli#549), so the script rebuilt it
    explicitly.
    """
    completed = process.run(
        (
            _pwsh(),
            "-NoProfile",
            "-Command",
            "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
            "[Environment]::GetEnvironmentVariable('Path','User')",
        ),
        check=False,
    )
    if not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)
    os.environ["PATH"] = completed.stdout.strip()
    _prepend_path(Path.home() / ".local" / "bin")


def _harness_python_venv(root: Path) -> Path:
    """Run the harness Python setup and return the venv's scripts directory."""
    setup = (
        root
        / "src"
        / "platforms"
        / "Windows"
        / "modules"
        / "setup"
        / "Invoke-HarnessPythonSetup.ps1"
    )
    completed = process.run(
        (
            _pwsh(),
            "-NoProfile",
            "-Command",
            f". {_quote(str(setup))}; (Invoke-HarnessPythonSetup).VenvScriptsDir",
        ),
        check=False,
    )
    _forward(completed)
    if not completed.ok:
        raise BootstrapError("", completed.returncode, reported=True)
    return Path(completed.stdout.strip())


def _export_github_path(venv: Path) -> None:
    """Append the directories CI needs in later steps to ``GITHUB_PATH``."""
    target = os.environ.get("GITHUB_PATH")
    if not target:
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


def _run_installer(installer: Path, install_dir: Path) -> None:
    """Run the GnuPG installer, stopping it when it outlives its deadline."""
    try:
        completed = process.run(
            (str(installer), "/S", f"/D={install_dir}"),
            timeout=_GNUPG_TIMEOUT_SECONDS,
            check=False,
        )
    except TimeoutError:
        console.info(
            f"Installer still running after {_GNUPG_TIMEOUT_SECONDS}s; stopping it."
        )
        return
    console.info(f"Install exit code: {completed.returncode}")


def _stop_gnupg_daemons() -> None:
    """Stop the GnuPG daemons a headless install can leave resident."""
    for daemon in _GNUPG_DAEMONS:
        process.run(
            ("taskkill", "/IM", f"{daemon}.exe", "/F"),
            check=False,
        )


def _gnupg_registered() -> bool:
    """Return whether Add/Remove Programs carries the GnuPG entry."""
    completed = process.run(
        (_pwsh(), "-NoProfile", "-Command", _GNUPG_REGISTERED_COMMAND),
        check=False,
    )
    return completed.ok and completed.stdout.strip() == "registered"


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
    _write(sys.stdout, completed.stdout)
    _write(sys.stderr, completed.stderr)


def _write(stream: TextIO, text: str) -> None:
    """Write ``text`` to ``stream``, replacing what its encoding cannot carry.

    WHY not the bare write: the console is cp1252 unless its code page says
    otherwise, while the capture decoded the child as UTF-8 with replacement, so
    a byte that would not decode is U+FFFD, which cp1252 cannot encode either.
    The write then raised and ended a run that had only reached the child's
    progress lines. Replacement is the policy the decode at
    :func:`nucleus.core.process.run` already applies, so one byte keeps one
    standing on both sides of the capture.
    """
    # WHY a missing encoding is not a failure: an in-memory sink records text as
    # text, so it carries nothing to narrow and nothing to lose.
    encoding: str | None = getattr(stream, "encoding", None)
    if encoding is None:
        stream.write(text)
    else:
        stream.write(text.encode(encoding, errors="replace").decode(encoding))
    stream.flush()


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
    if not value:
        console.error(f"{name} is not set")
    return value


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"

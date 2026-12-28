"""The Windows bootstrap flow: WinGet pins, GnuPG, uv tools, and the apply handoff.

Windows converges the same per-dependency status sequence POSIX does, one line
per dependency with an install only when it is missing or older than its pin.
WinGet and stock Windows PowerShell 5.1 are host prerequisites that bootstrap
never installs. PowerShell 7 and the pinned modules are check-only, and the
harness Python environment belongs to apply.
"""

import base64
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import stream
from nucleus_bootstrap import console, handoff, runner, status, versions
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options
from nucleus_bootstrap.runner import Runner
from nucleus_packages import pwsh_module
from nucleus_packages.spec import COMMAND_SPEC as PACKAGES_SPEC
from nucleus_windows import privilege

"""Public API of this module."""
__all__ = (
    "install_gnupg",
    "install_winget_tool",
    "provision_pwsh_modules",
    "run",
    "selected_dependencies",
)

"""The WinGet id of every dependency that has one.

PowerShell 7 is here because it is a check-only dependency on every host, and
``Microsoft.DSC`` is here because the Windows apply runs DSC before it can
install anything else.
"""
_WINGET_IDS: dict[str, str] = {
    "7zip": "7zip.7zip",
    "actionlint": "rhysd.actionlint",
    "bun": "Oven-sh.Bun",
    "dsc": "Microsoft.DSC",
    "packer": "Hashicorp.Packer",
    "pinact": "suzuki-shunsuke.pinact",
    "pwsh": "Microsoft.PowerShell",
    "shfmt": "mvdan.shfmt",
    "sops": "SecretsOPerationS.SOPS",
    "taplo": "tamasfe.taplo",
    "yq": "MikeFarah.yq",
    "zizmor": "zizmor.zizmor",
}

"""The check-only tools that come from ``uv tool install`` instead of WinGet."""
_UV_TOOLS: frozenset[str] = frozenset({"check-jsonschema", "yamllint"})

"""The shared pins that are POSIX-only, with the line that says so."""
_POSIX_ONLY: Mapping[str, str] = {
    "treefmt": "treefmt is POSIX-only; Windows checks do not use it.",
}

"""The directory WinGet writes its shims into, below ``%LOCALAPPDATA%``."""
_WINGET_LINKS = Path("Microsoft") / "WinGet" / "Links"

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

"""The label every bootstrap child line carries."""
_LABEL = "bootstrap"

"""The elevated step that lands the payload and extends the machine ``Path``.

WHY elevated: ``%ProgramFiles%`` and the machine ``Path`` are machine state
that a non-elevated child cannot write. The script reads its arguments from the
environment so no path has to survive a second quoting layer.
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


def run(root: Path, options: Options, pinned: versions.Versions) -> int:
    """Run the Windows bootstrap flow and return its exit status."""
    report = runner.report(options.verbose)
    child = runner.runner(report)
    _require_prerequisites()
    dependencies = selected_dependencies(pinned, options.with_check_deps)
    problems = status.Problems().with_results(
        status.probe_dependencies(dependencies, run=child)
    )
    problems.report()
    for dependency in dependencies:
        _converge(
            pinned,
            dependency,
            run=child,
            force_admin=options.force_admin,
        )
    if options.with_check_deps:
        provision_pwsh_modules(root, run=child)
    _export_github_path()
    if options.apply_arguments is not None:
        return handoff.run(root, options.apply_arguments)
    console.say(
        "dependencies ready. Run 'uv run --locked scripts/apply.py' to configure this host."
    )
    return 0


def selected_dependencies(
    pinned: versions.Versions, with_check_deps: bool
) -> tuple[status.Dependency, ...]:
    """Return the dependencies to converge, in install order.

    The platform file's provision keys come first, then the shared check keys
    when opted in. Entry-owned tools and Nix installer keys carry no package,
    duplicates keep their first position, and a pin scoped to another platform
    is skipped.
    """
    dependencies: list[status.Dependency] = []
    names: set[str] = set()
    sections = ("provision", "check") if with_check_deps else ("provision",)
    for section in sections:
        for key in pinned.keys(section):
            if versions.is_nix_installer_key(key):
                continue
            tool = versions.tool_for_key(key)
            if versions.is_entry_owned_tool(tool) or tool in names:
                continue
            scope = versions.tool_scope(pinned, tool)
            if scope is not None and scope != "windows":
                continue
            names.add(tool)
            dependencies.append(
                status.dependency(
                    tool,
                    pinned.tool_version(tool),
                    platform="windows",
                    scope=scope,
                )
            )
    return tuple(dependencies)


def install_winget_tool(identifier: str, version: str, *, run: Runner) -> None:
    """Install ``identifier`` at ``version``, where ``latest`` accepts any release.

    An exact pin never falls back to the newest release: the verified
    post-install version is what proves the pin landed, so a pin WinGet cannot
    satisfy has to fail rather than silently install something else.
    """
    _winget_install(identifier, None if version == "latest" else version, run=run)


def install_gnupg(pinned: versions.Versions, *, run: Runner, force_admin: bool) -> Path:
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
    # WHY before the download: the probe checks the landed install at its
    # explicit path because PATH can resolve to another GnuPG (for example
    # Git's bundled copy), and a landed install absent from the process PATH
    # is still the pin this host has.
    if _reports_version(gpg, version, run=run):
        return gpg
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
        _unpack_installer(installer, stage, run=run)
        _install_payload(stage, install_dir, run=run, force_admin=force_admin)
    if not _reports_version(gpg, version, run=run):
        console.error(f"GnuPG {gpg} does not report version {version}")
    return gpg


def provision_pwsh_modules(root: Path, *, run: Runner) -> None:
    """Converge every lockfile-pinned PowerShell module, one status line each.

    The install is the ``install-pwsh-module`` verb of ``nucleus packages``, so a
    module converges the same way it does during activation. The verb installs
    at CurrentUser scope, which this account owns; a shadow it cannot remove is
    reported by that verb, naming the copy that blocks the pin.
    """
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        console.error("pwsh is required to converge the pinned PowerShell modules")
    lockfile = root / "src" / "lockfiles" / "lockfile.json"
    results = status.probe_lockfile_modules(lockfile, _module_listing(pwsh, run))
    status.Problems().with_results(results).report()

    def verify(dependency: status.Dependency, _path: Path) -> status.ProbeResult:
        """Re-list the installed modules and report this module's version."""
        minimum = dependency.minimum if dependency.minimum is not None else "0"
        probed = status.probe_modules(
            ((dependency.name, minimum),), _module_listing(pwsh, run)
        )
        return probed[0]

    for result in results:
        dependency = result.dependency

        def install(
            module: status.Dependency = dependency,
        ) -> Path:
            """Install one pinned module and return its placeholder location."""
            code = pwsh_module.run(
                core_cli.parse(
                    PACKAGES_SPEC,
                    (
                        "install-pwsh-module",
                        pwsh,
                        module.name,
                        module.minimum or "0",
                    ),
                ),
                run=run,
            )
            if code != 0:
                raise BootstrapError("", code, reported=True)
            return Path()

        status.converge(dependency, result, install, run=run, verify=verify)


def _converge(
    pinned: versions.Versions,
    dependency: status.Dependency,
    *,
    run: Runner,
    force_admin: bool,
) -> None:
    """Converge one dependency, or name the shared pin this host does not carry."""
    skipped = _POSIX_ONLY.get(dependency.name)
    if skipped is not None:
        console.info(skipped)
        return
    status.converge(
        dependency,
        status.probe(dependency, run=run),
        _installer(pinned, dependency, run=run, force_admin=force_admin),
        run=run,
    )


def _installer(
    pinned: versions.Versions,
    dependency: status.Dependency,
    *,
    run: Runner,
    force_admin: bool,
) -> Callable[[], Path]:
    """Return the install step for ``dependency``, which returns its binary path."""

    def install() -> Path:
        """Install one dependency, then resolve the binary the refresh made visible."""
        installed: Path | None = None
        identifier = _WINGET_IDS.get(dependency.name)
        if dependency.name == "gnupg":
            # WHY keep the returned path: the elevated step appends GnuPG to the
            # machine Path, so Git's bundled gpg can come first on PATH and
            # `which` would verify the wrong binary.
            installed = install_gnupg(pinned, run=run, force_admin=force_admin)
        elif identifier is not None:
            install_winget_tool(identifier, dependency.minimum or "latest", run=run)
        elif dependency.name in _UV_TOOLS:
            _install_uv_tool(dependency.name, dependency.minimum or "latest", run=run)
        else:
            console.error(
                f"dependency '{dependency.name}' has no Windows install mapping "
                "in nucleus bootstrap"
            )
        # WHY after every install: WinGet writes PATH in the registry, which no
        # running child sees until the terminal restarts (winget-cli#549), so the
        # verification probe needs the refresh to find what was just installed.
        _refresh_path(run=run)
        if installed is not None:
            return installed
        return _resolve_binary(dependency)

    return install


def _resolve_binary(dependency: status.Dependency) -> Path:
    """Return the first installed binary of ``dependency``, or name the missing set."""
    for binary in dependency.binaries:
        found = shutil.which(binary)
        if found is not None:
            return Path(found)
    console.error(
        f"{dependency.name} was installed but none of its binaries "
        f"({', '.join(dependency.binaries)}) is on PATH"
    )


def _require_prerequisites() -> None:
    """Report every missing host prerequisite, then one summary error.

    WinGet and stock Windows PowerShell 5.1 are what a fresh Windows machine
    already carries; bootstrap never installs either, so a missing one has to be
    named rather than worked around.
    """
    required: tuple[tuple[str, str], ...] = (
        ("winget", "winget is required but was not found in PATH."),
        (
            "powershell",
            "Windows PowerShell 5.1 is required but was not found in PATH.",
        ),
    )
    problems = status.Problems()
    for name, message in required:
        if shutil.which(name) is None:
            problems = problems.with_message(message)
    problems.report()


def _is_winget_no_applicable_upgrade(status_code: int) -> bool:
    """Return whether ``status_code`` is WinGet's no-applicable-upgrade code.

    WHY the mask: Windows reports the status as an unsigned 32-bit value and
    POSIX reports ``-N`` for signal ``N``, so one mask compares the bits both
    ways. The signed spelling of this code masks to the same value, and no
    signal number can produce it.
    """
    return (status_code & _EXIT_STATUS_BITS) == _WINGET_NO_APPLICABLE_UPGRADE


def _winget_install(
    identifier: str, version: str | None = None, *, run: Runner
) -> None:
    """Run one winget install, tolerating only the already-current code."""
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
        completed = run(
            ("winget", *arguments),
            display=stream.Display.LIVE,
            label=_LABEL,
            timeout=_WINGET_TIMEOUT_SECONDS,
            check=False,
        )
    except TimeoutError:
        console.error(
            f"winget install for '{identifier}' timed out after "
            f"{_WINGET_TIMEOUT_SECONDS} seconds"
        )
    if completed.returncode == 0:
        return
    if _is_winget_no_applicable_upgrade(completed.returncode):
        console.info(
            f"Package '{identifier}' is already installed at the requested "
            "version (or newer available version is not applicable)."
        )
        return
    pin = "the latest release" if version is None else f"version {version}"
    console.error(
        f"Failed to install package '{identifier}' at {pin} with winget. "
        f"Exit code: {completed.returncode}"
    )


def _install_uv_tool(name: str, version: str, *, run: Runner) -> None:
    """Install a declared Python check tool with ``uv tool install``."""
    if shutil.which("uv") is None:
        console.error(f"uv is required to install {name}")
    spec = name if version == "latest" else f"{name}=={version}"
    completed = run(
        ("uv", "tool", "install", spec),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        console.error(
            f"failed to install {name} via 'uv tool install {spec}' "
            f"(exit {completed.returncode})"
        )


def _refresh_path(*, run: Runner) -> None:
    """Add the machine and user registry ``Path`` values to this process's ``PATH``.

    WinGet writes PATH in the registry, invisible to this and child processes
    until the terminal restarts (winget-cli#549), so bootstrap still reads the
    registry directly. The values are merged into the process ``PATH``:
    inherited entries keep their positions, and a registry entry that is not
    already present is appended, so a caller that contributes a directory
    outside the registry, such as GitHub Actions' tool cache, keeps it.
    """
    completed = run(
        (
            _windows_powershell(),
            "-NoProfile",
            "-Command",
            (
                "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
                "[Environment]::GetEnvironmentVariable('Path','User')"
            ),
        ),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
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


def _export_github_path() -> None:
    """Append the directories CI needs in later steps to ``GITHUB_PATH``."""
    target = os.environ.get("GITHUB_PATH")
    if not bool(target):
        return
    local = Path(_required_environment("LOCALAPPDATA"))
    candidates = (
        local / _WINGET_LINKS,
        local / "uv",
        Path.home() / ".local" / "bin",
    )
    with Path(target).open("a", encoding="utf-8") as stream:
        for candidate in candidates:
            if candidate.is_dir():
                stream.write(f"{candidate}\n")


def _module_listing(pwsh: str, run: Runner) -> str:
    """Return the installed-module listing ``pwsh`` reports."""
    completed = run(
        (pwsh, "-NoProfile", "-Command", status.MODULE_LISTING_COMMAND),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        console.error(
            f"failed to list the PowerShell modules: pwsh exited with status "
            f"{completed.returncode}"
        )
    return completed.stdout


def _unpack_installer(installer: Path, stage: Path, *, run: Runner) -> None:
    """Unpack the pinned installer's payload into ``stage``, ready to be landed.

    The layout is the one the installer would have written and Scoop's ``gpg``
    package reproduces: the archive root holds ``bin`` and ``share``,
    ``$PLUGINSDIR`` is NSIS's own scratch directory, an empty ``bin/gpgconf.ctl``
    marks the tree portable (``common/homedir.c`` ``check_portable_app``) so gpg
    finds its siblings without the registry value the installer would have
    written, and ``gpg2.exe`` stays for callers that ask for it by that name.
    """
    stage.mkdir(parents=True)
    completed = run(
        (str(_seven_zip()), "x", "-y", f"-o{stage}", str(installer)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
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


def _install_payload(
    stage: Path, install_dir: Path, *, run: Runner, force_admin: bool
) -> None:
    """Copy the unpacked payload into ``install_dir`` and extend the machine ``Path``.

    WHY elevated: both are machine state that a non-elevated child cannot
    write. An already elevated ``--force-admin`` caller runs the payload step
    directly; a nonadmin needs an interactive console for the UAC launch, while
    strict or consoleless callers fail before ``RunAs``.
    """
    encoded = base64.b64encode(_GNUPG_ELEVATED_STEP.encode("utf-16-le")).decode("ascii")
    values: Mapping[str, str] = {
        "NUCLEUS_ELEVATED_ENCODED": encoded,
        "NUCLEUS_ELEVATED_PWSH": _windows_powershell(),
        "NUCLEUS_GPG_BIN": str(install_dir / "bin"),
        "NUCLEUS_GPG_DIR": str(install_dir),
        "NUCLEUS_GPG_STAGE": str(stage),
    }
    if force_admin and privilege.is_administrator():
        command = (_windows_powershell(), "-NoProfile", "-EncodedCommand", encoded)
    else:
        if not privilege.is_interactive():
            console.error(
                "GnuPG installation needs an interactive console to escalate to "
                "Administrator; run it interactively, or use --force-admin from "
                "an elevated Administrator session"
            )
        command = (
            _windows_powershell(),
            "-NoProfile",
            "-Command",
            _GNUPG_ELEVATED_LAUNCH,
        )
    completed = run(
        command,
        display=stream.Display.LIVE,
        label=_LABEL,
        env={**os.environ, **values},
        check=False,
    )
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


def _reports_version(gpg: Path, version: str, *, run: Runner) -> bool:
    """Return whether the file ``gpg`` reports ``version`` on its first line."""
    if not gpg.is_file():
        return False
    completed = run(
        (str(gpg), "--version"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    first = completed.stdout.splitlines()[0] if completed.stdout else ""
    return version in first


def _download(url: str, destination: Path) -> None:
    """Download ``url`` to ``destination``."""
    try:
        urllib.request.urlretrieve(url, destination)
    except OSError as error:
        console.error(f"Failed to download {url}: {error}")


def _windows_powershell() -> str:
    """Return stock Windows PowerShell 5.1, or abandon the run naming it.

    WHY not ``pwsh``: PowerShell 7 is a check-only dependency, so a fresh machine
    has only the stock 5.1 that every prerequisite step here must run under.
    """
    return _require_command(
        "powershell", "Windows PowerShell 5.1 is required but was not found in PATH."
    )


def _require_command(name: str, message: str) -> str:
    """Return the resolved path of ``name``, or abandon the run with ``message``."""
    resolved = shutil.which(name)
    if resolved is None:
        console.error(message)
    return resolved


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

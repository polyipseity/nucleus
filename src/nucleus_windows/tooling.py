"""Tooling helpers: sccache cache collection, pre-flight tool check, and WinGet lookup.

sccache has no ``--clear`` flag, so its local disk cache is removed directly
after the server is stopped, and the cache directory itself survives so the next
build writes into the same path. The tool check ends the run with a provisioning
hint when a tool is missing and never installs one from here, since bootstrap
and activation provision tools. The WinGet declaration and installed package
directories are read here so callers do not repeat the lookup rules.

The environment arrives as a ``Mapping[str, str]`` instead of being read from
``os.environ``, so the unset-variable cases are testable on any host. Each side
effect -- the ``sccache --stop-server`` child, the cache tree deletion, and the
``pwsh`` child that lists installed modules -- sits behind its own function.
"""

import shutil
import sys
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Literal, cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ToolingError",
    "assert_tool_available",
    "clear_sccache_cache",
    "enabled_packages",
    "newest_winget_package",
    "sccache_cache_dir",
    "winget_package_file",
)

"""The two probes a tool check accepts."""
type ToolType = Literal["Command", "Module"]

"""The tool name, which is also the command label its reported lines carry."""
_SCCACHE = "sccache"

"""The cache directory's segments below ``%LOCALAPPDATA%``."""
_CACHE_LEAF = ("Mozilla", "sccache")

"""The PowerShell that writes a line when the module is installed and nothing when not."""
_MODULE_PROBE = "if (Get-Module -ListAvailable -Name __NAME__) { Write-Output 'found' }"

"""The declared WinGet package set that the packages DSC file narrows to."""
_WINGET_PACKAGES = (
    Path("src") / "nucleus_windows" / "host" / "system" / "winget-packages.json"
)

"""The warning a WinGet package declaration that cannot be read reports."""
_WINGET_PARSE_WARNING = "winget-packages.json parse failed, emitting all packages"


class ToolingError(Exception):
    """A pre-flight probe or cache path that cannot be answered."""


def sccache_cache_dir(environ: Mapping[str, str]) -> str:
    """Return the local sccache disk cache directory ``environ`` names.

    A non-empty ``SCCACHE_DIR`` wins, and a blank one falls through. The default
    is ``%LOCALAPPDATA%\\Mozilla\\sccache``.

    A null or blank ``LOCALAPPDATA`` raises the parameter-binding text, because
    a relative path would name the working directory instead of the cache.
    """
    configured = environ.get("SCCACHE_DIR", "")
    if configured:
        return configured
    local_app_data = environ.get("LOCALAPPDATA")
    if not bool(local_app_data):
        reason = "null" if local_app_data is None else "an empty string"
        raise ToolingError(
            f"Cannot bind argument to parameter 'Path' because it is {reason}."
        )
    return str(PureWindowsPath(local_app_data, *_CACHE_LEAF))


def clear_sccache_cache(
    environ: Mapping[str, str],
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Stop the sccache server and delete the local cache files.

    A host without sccache warns and does nothing: a tool that is not installed
    has no cache to collect. The cache directory itself stays, because only its
    children are deleted rather than the directory.
    """
    sccache = shutil.which(_SCCACHE)
    if sccache is None:
        _emit(
            _SCCACHE, "sccache not installed, skipping sccache cache gc", Level.WARNING
        )
        return
    _emit(_SCCACHE, "clearing cache", None)
    _stop_server(sccache, report=report, stage=stage)
    _clear_cache_dir(Path(sccache_cache_dir(environ)))


def assert_tool_available(
    name: str,
    tool_type: str = "Command",
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Verify that the required tool ``name`` is available.

    ``tool_type`` selects the probe: ``Command`` for a program on ``PATH`` and
    ``Module`` for a PowerShell module ``Get-Module -ListAvailable`` lists. A
    ``str`` rather than :data:`ToolType` because either spelling is accepted in
    any case, and any other value raises the parameter-binding text.

    A missing tool writes the error line and ends the run with status 1. The
    check never installs anything: provisioning and pre-flight are separate, and
    a check that provisioned would hide a broken apply.
    """
    if _tool_available(name, _validated_type(tool_type), report=report, stage=stage):
        return
    # WHY a bare print: the line is written unprefixed, because the message
    # already carries its own ``check: error:`` prefix.
    print(
        f"check: error: {name} is required but was not found. "
        "Run bootstrap or nucleus apply to install it."
    )
    raise SystemExit(1)


def enabled_packages(repo_root: Path, command: str) -> tuple[str, ...]:
    """Return the WinGet package ids the declared set enables.

    An absent or unreadable declaration keeps every package, reporting a warning
    and continuing: a conversion without the declaration still converges, it
    just does not narrow. ``command`` labels the lines this reports.
    """
    declaration = repo_root / _WINGET_PACKAGES
    if not declaration.is_file():
        _emit(
            command,
            f"winget-packages.json not found at {declaration}, emitting all packages",
            Level.WARNING,
        )
        return ()
    try:
        document = jsonio.read(declaration)
    except OSError, ValueError:
        _emit(command, _WINGET_PARSE_WARNING, Level.WARNING)
        return ()
    packages = _member(document, "packages")
    if not isinstance(packages, list):
        _emit(command, _WINGET_PARSE_WARNING, Level.WARNING)
        return ()
    enabled = tuple(
        dict.fromkeys(
            name
            for name in cast("list[JSON]", packages)
            if isinstance(name, str) and name
        )
    )
    _emit(
        command,
        f"loaded {len(enabled)} enabled WinGet packages from winget-packages.json",
        None,
    )
    return enabled


def newest_winget_package(pattern: str, environ: Mapping[str, str]) -> Path | None:
    """Return the newest WinGet package directory matching ``pattern``, if any."""
    local_app_data = _required_environment(environ, "LOCALAPPDATA")
    packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
    matches = sorted(packages.glob(pattern), reverse=True)
    return matches[0] if matches else None


def winget_package_file(pattern: str, name: str, environ: Mapping[str, str]) -> str:
    """Return ``name`` inside the newest WinGet package matching ``pattern``."""
    package = newest_winget_package(pattern, environ)
    if package is None:
        return ""
    candidate = package / name
    return str(candidate) if candidate.is_file() else ""


def _validated_type(tool_type: str) -> ToolType:
    """Return the accepted spelling of ``tool_type``, matched without case."""
    accepted = ("Command", "Module")
    for candidate in accepted:
        if tool_type.casefold() == candidate.casefold():
            return candidate
    spelled = ",".join(accepted)
    raise ToolingError(
        "Cannot validate argument on parameter 'Type'. "
        f'The argument "{tool_type}" does not match the "{spelled}" pattern. '
        f'Supply an argument that matches "{spelled}" and try the command again.'
    )


def _tool_available(
    name: str,
    tool_type: ToolType,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether ``name`` resolves, by the probe ``tool_type`` selects.

    A ``Command`` is looked up on ``PATH``, the only scope a pre-flight asks
    about; an alias or function is not a provisioned tool.
    """
    if tool_type == "Command":
        return shutil.which(name) is not None
    return _module_available(name, report=report, stage=stage)


def _module_available(
    name: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Return whether ``Get-Module -ListAvailable`` lists the module ``name``.

    WHY one function: a module lives in the PowerShell session's module path,
    which a Python process cannot read, so the listing is a child and this is the
    only place that spawns one.
    """
    completed = stream.run(
        (
            process.executable("pwsh"),
            "-NoProfile",
            "-Command",
            _MODULE_PROBE.replace("__NAME__", _quote(name)),
        ),
        display=stream.Display.LIVE,
        label="tooling",
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return bool(completed.stdout.strip())


def _stop_server(
    sccache: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Stop the running sccache server, whatever it answers.

    WHY one function: the server is a per-user process holding the cache open, so
    it has to go before the delete, and every stop this module performs is here.

    WHY the exit is ignored: the server need not be running and a refused stop
    leaves the same state as no server at all.
    """
    stream.run(
        (sccache, "--stop-server"),
        display=stream.Display.LIVE,
        label=_SCCACHE,
        check=False,
        report=report,
        stage=stage,
    )


def _clear_cache_dir(cache_dir: Path) -> None:
    """Delete every entry inside ``cache_dir``, keeping the directory.

    WHY one function: a disk cache is host state this repository removes on
    purpose, and this is the only place that deletes one.
    """
    if not cache_dir.is_dir():
        return
    for entry in cache_dir.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _member(value: JSON, key: str) -> JSON:
    """Return ``value[key]`` when ``value`` is an object, else ``None``."""
    if not isinstance(value, Mapping):
        return None
    return cast("Mapping[str, JSON]", value).get(key)


def _required_environment(environ: Mapping[str, str], name: str) -> str:
    """Return ``environ[name]``, refusing to invent a value."""
    value = environ.get(name, "")
    if not value.strip():
        raise ToolingError(f"{name} is unset, the Windows apply needs it")
    return value


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

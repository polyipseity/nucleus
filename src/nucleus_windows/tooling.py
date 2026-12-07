"""sccache cache collection and the pre-flight tool check, in one module.

These are ``src/platforms/Windows/modules/Invoke-SccacheManagement.ps1`` and
``src/platforms/Windows/modules/Ensure-Tool.psm1``. sccache has no ``--clear``
flag, so its local disk cache is removed directly after the server is stopped,
and the cache directory itself survives so the next build writes into the same
path. The tool check is the Windows counterpart of ``ensure_tool`` in
``src/scripts/lib.sh``: a missing tool ends the run with a provisioning hint and
is never installed from here, since bootstrap and activation provision tools.

The environment arrives as a ``Mapping[str, str]`` instead of being read from
``os.environ``, so the unset-variable cases are testable on any host. Each side
effect -- the ``sccache --stop-server`` child, the cache tree deletion, and the
``pwsh`` child that lists installed modules -- sits behind its own function.
"""

import shutil
import sys
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Literal

from nucleus.core import output, process
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "ToolingError",
    "assert_tool_available",
    "clear_sccache_cache",
    "sccache_cache_dir",
)

"""The two probes the original's ``[ValidateSet('Command', 'Module')]`` accepted."""
type ToolType = Literal["Command", "Module"]

"""The tool name, which is also the command label its reported lines carry."""
_SCCACHE = "sccache"

"""The cache directory's segments below ``%LOCALAPPDATA%``."""
_CACHE_LEAF = ("Mozilla", "sccache")

"""The PowerShell that writes a line when the module is installed and nothing when not."""
_MODULE_PROBE = "if (Get-Module -ListAvailable -Name __NAME__) { Write-Output 'found' }"


class ToolingError(Exception):
    """A pre-flight probe or cache path the original refused to answer."""


def sccache_cache_dir(environ: Mapping[str, str]) -> str:
    """Return the local sccache disk cache directory ``environ`` names.

    A non-empty ``SCCACHE_DIR`` wins, and a blank one falls through, as a falsy
    ``$env:SCCACHE_DIR`` did. The default is ``%LOCALAPPDATA%\\Mozilla\\sccache``.

    A null or blank ``LOCALAPPDATA`` raises the text ``Join-Path`` raised, because
    a relative path would name the working directory instead of the cache.
    """
    configured = environ.get("SCCACHE_DIR", "")
    if configured:
        return configured
    local_app_data = environ.get("LOCALAPPDATA")
    if not local_app_data:
        reason = "null" if local_app_data is None else "an empty string"
        raise ToolingError(
            f"Cannot bind argument to parameter 'Path' because it is {reason}."
        )
    return str(PureWindowsPath(local_app_data, *_CACHE_LEAF))


def clear_sccache_cache(environ: Mapping[str, str]) -> None:
    """Stop the sccache server and delete the local cache files.

    A host without sccache warns and does nothing, as the original did: a tool
    that is not installed has no cache to collect. The cache directory itself
    stays, because the original deleted its children rather than the directory.
    """
    sccache = shutil.which(_SCCACHE)
    if sccache is None:
        _emit(
            _SCCACHE, "sccache not installed; skipping sccache cache gc", Level.WARNING
        )
        return
    _emit(_SCCACHE, "clearing cache", None)
    _stop_server(sccache)
    _clear_cache_dir(Path(sccache_cache_dir(environ)))


def assert_tool_available(name: str, tool_type: str = "Command") -> None:
    """Verify that the required tool ``name`` is available.

    ``tool_type`` selects the probe: ``Command`` for a program on ``PATH`` and
    ``Module`` for a PowerShell module ``Get-Module -ListAvailable`` lists. A
    ``str`` rather than :data:`ToolType` because either spelling is accepted in
    any case, as the original's ``ValidateSet`` accepted it, and any other value
    raises the parameter-binding text.

    A missing tool writes the original's line and ends the run with status 1. The
    check never installs anything: provisioning and pre-flight are separate, and
    a check that provisioned would hide a broken apply.
    """
    if _tool_available(name, _validated_type(tool_type)):
        return
    # WHY a bare print: the original's ``Write-Output`` wrote the line unprefixed,
    # because the message already carries its own ``check: error:`` prefix.
    print(
        f"check: error: {name} is required but was not found. "
        "Run bootstrap or nucleus-apply to install it."
    )
    raise SystemExit(1)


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


def _tool_available(name: str, tool_type: ToolType) -> bool:
    """Return whether ``name`` resolves, by the probe ``tool_type`` selects.

    A ``Command`` is looked up on ``PATH``, the only scope a pre-flight asks
    about; an alias or function is not a provisioned tool.
    """
    if tool_type == "Command":
        return shutil.which(name) is not None
    return _module_available(name)


def _module_available(name: str) -> bool:
    """Return whether ``Get-Module -ListAvailable`` lists the module ``name``.

    WHY one function: a module lives in the PowerShell session's module path,
    which a Python process cannot read, so the listing is a child and this is the
    only place that spawns one.
    """
    completed = process.run(
        (
            process.executable("pwsh"),
            "-NoProfile",
            "-Command",
            _MODULE_PROBE.replace("__NAME__", _quote(name)),
        ),
        check=False,
    )
    return bool(completed.stdout.strip())


def _stop_server(sccache: str) -> None:
    """Stop the running sccache server, whatever it answers.

    WHY one function: the server is a per-user process holding the cache open, so
    it has to go before the delete, and every stop this module performs is here.

    WHY both streams and the exit are dropped: the original sent stderr to
    ``$null`` and never read ``$LASTEXITCODE``, because the server need not be
    running and a refused stop leaves the same state as no server at all.
    """
    process.run((sccache, "--stop-server"), check=False)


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


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command``, which the original named."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

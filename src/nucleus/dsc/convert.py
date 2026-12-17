"""Merge the lockfile's WinGet pins into a DSC v3 document.

The DSC v3 document a Windows apply hands to the engine carries no version
pins, so this injects them from ``lockfile.json`` and drops the ``Microsoft.WinGet/Package``
resources the host has disabled. A missing or unreadable lockfile copies the
config as-is, which is the original's deliberate degradation: an apply without
pins still converges, it just floats.
"""

import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("convert",)

"""The command name the conversion reports under."""
_COMMAND = "winget-dsc"

"""A resource block's opening line, at the v3 document's two-space indent."""
_RESOURCE = re.compile(r"^  - name:")

"""A WinGet package resource, which is the only kind the filter drops."""
_WINGET_RESOURCE = re.compile(r"^    type:\s+Microsoft\.WinGet/Package\s*$")

"""A resource's properties-level package id."""
_ID = re.compile(r"^      id:\s+(.+)$")

"""The source line an injected version has to follow."""
_SOURCE = re.compile(r"^      source:\s+winget$")


def convert(
    config_path: Path,
    lockfile_path: Path,
    output_path: Path,
    enabled_packages: Iterable[str] | None = None,
) -> str:
    """Write ``output_path`` as ``config_path`` pinned and filtered, returning it.

    ``enabled_packages`` enforces the single-source overlap flag on a host that
    does not run Nix. When it is ``None`` every resource survives, so the flag is
    unset rather than empty.
    """
    versions = _versions(lockfile_path)
    if not config_path.is_file():
        raise FileNotFoundError(f"winget-dsc: source DSC not found at {config_path}")
    lines = config_path.read_text().splitlines()
    enabled = None if enabled_packages is None else set(enabled_packages)
    kept: list[str] = []
    buffer: list[str] = []
    in_resource = False
    for line in lines:
        if _RESOURCE.match(line):
            if in_resource:
                _flush(kept, buffer, enabled, versions)
            buffer = []
            in_resource = True
            buffer.append(line)
            continue
        if in_resource:
            buffer.append(line)
            continue
        kept.append(line)
    if in_resource:
        _flush(kept, buffer, enabled, versions)
    output_path.write_text("".join(f"{line}\n" for line in kept))
    output.emit(
        _COMMAND,
        f"wrote {output_path}",
        level=None,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    return str(output_path)


def _versions(lockfile_path: Path) -> Mapping[str, str] | None:
    """Return the lockfile's WinGet pins, or ``None`` when it declares none."""
    if not lockfile_path.is_file():
        _warn(f"lockfile not found at {lockfile_path}, copying config as-is")
        return None
    try:
        declaration = jsonio.read(lockfile_path)
    except ValueError:
        _warn("lockfile parse failed, copying config as-is")
        return None
    if not isinstance(declaration, dict):
        _warn("lockfile parse failed, copying config as-is")
        return None
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which the
    # decoded JSON already carries.
    section = cast("Mapping[str, object]", declaration).get("winget")
    if not isinstance(section, dict):
        return None
    return {
        name: value
        for name, value in cast("Mapping[str, object]", section).items()
        if isinstance(name, str) and isinstance(value, str)
    }


def _flush(
    kept: list[str],
    buffer: Sequence[str],
    enabled: set[str] | None,
    versions: Mapping[str, str] | None,
) -> None:
    """Append the buffered resource unless the filter drops it, pinning its package."""
    is_winget = any(_WINGET_RESOURCE.match(line) for line in buffer)
    winget_id = _resource_id(buffer)
    keep = (
        enabled is None
        or not is_winget
        or (winget_id is not None and winget_id in enabled)
    )
    if not keep:
        return
    if not is_winget or winget_id is None or versions is None:
        kept.extend(buffer)
        return
    if winget_id not in versions:
        _warn(f"package '{winget_id}' has no lockfile pin; leaving it unpinned")
        kept.extend(buffer)
        return
    pinned, injected = _insert_version(buffer, versions[winget_id])
    if not injected:
        _warn(
            f"package '{winget_id}' has no 'source: winget' line; leaving it unpinned"
        )
    kept.extend(pinned)


def _resource_id(buffer: Sequence[str]) -> str | None:
    """Return the top-level package id declared in ``buffer``, if any."""
    for line in buffer:
        identifier = _ID.match(line)
        if identifier is not None:
            return identifier.group(1)
    return None


def _insert_version(buffer: Sequence[str], version: str) -> tuple[list[str], bool]:
    """Return ``buffer`` with ``version`` after its source line, and whether it fit."""
    pinned: list[str] = []
    injected = False
    for line in buffer:
        pinned.append(line)
        if not injected and _SOURCE.match(line):
            pinned.append(f"      version: {version}")
            injected = True
    return pinned, injected


def _warn(message: str) -> None:
    """Report one warning line under this module's command name."""
    output.emit(
        _COMMAND,
        message,
        level=Level.WARNING,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

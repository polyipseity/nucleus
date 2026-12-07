"""Merge the lockfile's WinGet pins into a DSC file.

The DSC file a Windows apply hands to the configuration service carries no
version pins, so this injects them from ``lockfile.json`` and drops the package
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
_COMMAND = "ConvertFrom-WingetLockfileToDsc"

"""A resource block's opening line, at the DSC file's four-space indent."""
_RESOURCE = re.compile(r"^    - resource:")

"""A WinGet package resource, which is the only kind the filter drops."""
_WINGET_RESOURCE = re.compile(r"^    - resource:\s+Microsoft\.WinGet\.Client/Package")

"""A resource's settings-level package id."""
_ID = re.compile(r"^        id:\s+(.+)$")

"""The source line an injected version has to follow."""
_SOURCE = re.compile(r"^        source:\s+winget$")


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
        raise FileNotFoundError(
            f"ConvertFrom-WingetLockfileToDsc: source DSC not found at {config_path}"
        )
    lines = config_path.read_text().splitlines()
    enabled = None if enabled_packages is None else set(enabled_packages)
    kept: list[str] = []
    buffer: list[str] = []
    in_resource = False
    winget_id: str | None = None
    is_winget = False
    for line in lines:
        if _RESOURCE.match(line):
            if in_resource:
                _flush(kept, buffer, enabled, is_winget, winget_id)
            buffer = []
            in_resource = True
            winget_id = None
            is_winget = _WINGET_RESOURCE.match(line) is not None
            buffer.append(line)
            continue
        if in_resource:
            buffer.append(line)
            identifier = _ID.match(line)
            if identifier is not None:
                winget_id = identifier.group(1)
            if _SOURCE.match(line) and winget_id is not None and winget_id in versions:
                buffer.append(f"        version: {versions[winget_id]}")
            continue
        kept.append(line)
    if in_resource:
        _flush(kept, buffer, enabled, is_winget, winget_id)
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


def _versions(lockfile_path: Path) -> Mapping[str, str]:
    """Return the lockfile's WinGet pins, or none when they cannot be read."""
    if not lockfile_path.is_file():
        _warn(f"lockfile not found at {lockfile_path}, copying config as-is")
        return {}
    try:
        declaration = jsonio.read(lockfile_path)
    except ValueError:
        _warn("lockfile parse failed, copying config as-is")
        return {}
    if not isinstance(declaration, dict):
        _warn("lockfile parse failed, copying config as-is")
        return {}
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which the
    # decoded JSON already carries.
    section = cast("Mapping[str, object]", declaration).get("winget")
    if not isinstance(section, dict) or not section:
        return {}
    return {
        name: value
        for name, value in cast("Mapping[str, object]", section).items()
        if isinstance(name, str) and isinstance(value, str)
    }


def _flush(
    kept: list[str],
    buffer: Sequence[str],
    enabled: set[str] | None,
    is_winget: bool,
    winget_id: str | None,
) -> None:
    """Append the buffered resource unless the filter drops it."""
    if (
        enabled is None
        or not is_winget
        or (winget_id is not None and winget_id in enabled)
    ):
        kept.extend(buffer)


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

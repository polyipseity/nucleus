"""Provision SteamCMD where RimSort expects it.

SteamCMD's location comes from the merged RimSort settings, because RimSort
looks for the executable at that exact path rather than searching the path.
"""

import sys
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, user_overlay
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("SteamCmdUser", "fetch_steamcmd", "provision_steamcmd")

"""Valve's SteamCMD archive."""
_STEAMCMD_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip"

"""The command name the SteamCMD step reports under."""
_STEAMCMD_COMMAND = "steamcmd"


@dataclass(frozen=True, slots=True)
class SteamCmdUser:
    """One user's SteamCMD provision request."""

    username: str
    """The user whose RimSort settings name the install path."""

    home: Path
    """That user's home directory, which ``~`` expands to."""


def provision_steamcmd(
    users: Sequence[SteamCmdUser],
    repo_root: Path,
    *,
    enabled: bool,
    host_key: str,
    download: Path,
) -> tuple[Path, ...]:
    """Provision SteamCMD for each user, returning the directories created.

    ``enabled`` false is a no-op, because RimSort's cleanup removes the settings
    keys and not the binary directory. ``download`` is the local archive, so
    fetching belongs to :func:`fetch_steamcmd` and this stays testable.
    """
    if not enabled:
        return ()
    provisioned: list[Path] = []
    for request in users:
        settings = _rimsort_settings(repo_root, request.username, host_key)
        declared = _steamcmd_path(settings)
        if not declared:
            _report(
                _STEAMCMD_COMMAND,
                f"No steamcmd_install_path for {request.username}; skipping.",
            )
            continue
        root = Path(declared.replace("~", str(request.home)))
        target = root / "steamcmd"
        if (target / "steamcmd.exe").is_file():
            continue
        _report(
            _STEAMCMD_COMMAND,
            f"Provisioning SteamCMD for {request.username} at {target}",
        )
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(download) as archive:
            archive.extractall(target)
        _report(_STEAMCMD_COMMAND, f"SteamCMD provisioned for {request.username}.")
        provisioned.append(target)
    return tuple(provisioned)


def fetch_steamcmd(destination: Path) -> Path:
    """Download Valve's archive to ``destination`` and return it."""
    with urllib.request.urlopen(_STEAMCMD_URL) as response:
        destination.write_bytes(response.read())
    return destination


def _rimsort_settings(
    repo_root: Path, username: str, host_key: str
) -> Mapping[str, JSON]:
    """Return the merged RimSort settings for one host and user.

    The host overlay wins on an overlapping key, which is the merge the Nix side
    performs, so both hosts read the same effective settings.
    """
    base_path = user_overlay.resolve_user_config_file(
        username, "rimsort", "rimsort.json", repo_root
    )
    base = _object(jsonio.read(base_path))
    # WHY `<Host>.<config>.<ext>`: the Nix side resolves the host overlay by that
    # shape (``mkUserOverlay.selectSource``), and it is the shape the repository
    # ships; the original asked for ``rimsort.<Host>.json``, which never existed.
    #
    # WHY the tolerance: the original probed with ``Test-Path`` and kept the base
    # settings when the overlay was absent, so a host with no overlay still
    # converges instead of stopping the apply.
    try:
        overlay_path = user_overlay.resolve_user_config_first_level_entry(
            username, "rimsort", f"{host_key}.rimsort.json", repo_root
        )
    except user_overlay.ConfigResolveError:
        return base
    if not overlay_path.is_file():
        return base
    return _deep_merge(base, _object(jsonio.read(overlay_path)))


def _deep_merge(
    base: Mapping[str, JSON], overlay: Mapping[str, JSON]
) -> dict[str, JSON]:
    """Return ``base`` with ``overlay`` winning on every overlapping key."""
    merged: dict[str, JSON] = dict(base)
    for key, value in overlay.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _deep_merge(_object(current), _object(value))
        else:
            merged[key] = value
    return merged


def _steamcmd_path(settings: Mapping[str, JSON]) -> str:
    """Return the install path the ``Default`` instance declares."""
    instances = settings.get("instances")
    if not isinstance(instances, dict):
        return ""
    default = _object(instances).get("Default")
    if not isinstance(default, dict):
        return ""
    declared = _object(default).get("steamcmd_install_path")
    return declared if isinstance(declared, str) else ""


def _object(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as an object, or an empty one when it is not."""
    if not isinstance(value, dict):
        return dict[str, JSON]()
    # WHY: narrowing a ``Mapping`` drops its key and value arguments, which
    # ``JSON`` itself declares.
    return cast("Mapping[str, JSON]", value)


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

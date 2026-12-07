"""Apply a WinGet DSC file and provision SteamCMD where RimSort expects it.

The DSC file may carry a wallpaper token, which is replaced in a temporary copy
so the source on disk stays untouched. SteamCMD's location comes from the
merged RimSort settings, because RimSort looks for the executable at that exact
path rather than searching the path.
"""

import os
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import config_resolve

"""Public API of this module."""
__all__ = ("DscError", "SteamCmdUser", "provision_steamcmd", "winget_configuration")

"""The token a DSC file carries where the wallpaper belongs."""
_WALLPAPER_TOKEN = "__NUCLEUS_ACTIVE_WALLPAPER__"

"""Valve's SteamCMD archive."""
_STEAMCMD_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip"

"""The command name the DSC step reports under."""
_WINGET_COMMAND = "winget"

"""The command name the SteamCMD step reports under."""
_STEAMCMD_COMMAND = "Invoke-SteamCMDSetup"


class DscError(RuntimeError):
    """A WinGet configuration run could not complete."""


@dataclass(frozen=True, slots=True)
class SteamCmdUser:
    """One user's SteamCMD provision request."""

    username: str
    """The user whose RimSort settings name the install path."""

    home: Path
    """That user's home directory, which ``~`` expands to."""


def winget_configuration(
    config_path: Path,
    *,
    wallpaper_path: str = "",
    existing_wallpaper: str = "",
    temp_dir: Path | None = None,
    fallback_wallpaper: Path | None = None,
    run: bool = True,
) -> Path:
    """Apply ``config_path``, returning the file WinGet was handed.

    The wallpaper resolves as the given path, then the registry value, then the
    pictures directory. ``run`` false performs the substitution and returns the
    copy without invoking WinGet, which is how the copy is inspected off Windows.
    """
    if not config_path.is_file():
        raise FileNotFoundError(f"WinGet DSC configuration not found: {config_path}")
    content = config_path.read_text()
    resolved = config_path
    if _WALLPAPER_TOKEN in content:
        effective = (
            wallpaper_path
            or existing_wallpaper
            or str(fallback_wallpaper or Path.home() / "Pictures" / "wallpapers")
        )
        # WHY a temporary copy rather than an edit: the DSC file is tracked, so
        # applying must not dirty the working tree.
        descriptor, name = tempfile.mkstemp(
            prefix="winget-config-", suffix=".yml", dir=temp_dir
        )
        # WHY close first: the descriptor ``mkstemp`` returns owns the file, and
        # writing through the path keeps this one call rather than two.
        os.close(descriptor)
        Path(name).write_text(content.replace(_WALLPAPER_TOKEN, effective))
        resolved = Path(name)
    _report(_WINGET_COMMAND, f"Applying WinGet DSC: {resolved}")
    if not run:
        return resolved
    completed = process.run(
        (
            "winget",
            "configure",
            "--accept-configuration-agreements",
            "--disable-interactivity",
            str(resolved),
        ),
        check=False,
    )
    if not completed.ok:
        raise DscError(
            f"winget configure failed for '{config_path}' with exit code "
            f"{completed.returncode}."
        )
    return resolved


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
    with urllib.request.urlopen(_STEAMCMD_URL) as response:  # noqa: S310
        destination.write_bytes(response.read())
    return destination


def _rimsort_settings(
    repo_root: Path, username: str, host_key: str
) -> Mapping[str, JSON]:
    """Return the merged RimSort settings for one host and user.

    The host overlay wins on an overlapping key, which is the merge the Nix side
    performs, so both hosts read the same effective settings.
    """
    base_path = config_resolve.resolve_user_config_file(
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
        overlay_path = config_resolve.resolve_user_config_first_level_entry(
            username, "rimsort", f"{host_key}.rimsort.json", repo_root
        )
    except config_resolve.ConfigResolveError:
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
        return {}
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

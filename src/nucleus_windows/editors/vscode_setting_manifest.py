"""Converging the managed VS Code user settings on both VS Code channels.

``Code`` and ``Code - Insiders`` each read a ``User\\settings.json`` below
``%APPDATA%``. A small managed key set is written to both, and every other key
the user or VS Code wrote is kept. When disabled, only the managed keys are
removed, and a file left holding nothing is deleted; a directory the channel
never created is not created just to clean it.

The original wrote the file through ``ConvertTo-Json``; this module writes it
through :mod:`nucleus.core.jsonio`, which sorts keys deterministically and ends
the file with one newline instead of the original's CRLF.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("VSCodeSettingManifestError", "sync_vscode_setting_manifest")

"""The VS Code channels whose user settings are converged."""
_CHANNELS = ("Code", "Code - Insiders")

"""The settings file inside a channel's directory."""
_SETTINGS_FILE = Path("User") / "settings.json"

"""The managed settings, as key and value, in the order the original wrote them."""
_MANAGED = (
    ("editor.fontSize", 14),
    ("nix.enableLanguageServer", True),
    ("rust-analyzer.check.command", "clippy"),
    ("workbench.colorTheme", "Default Dark Modern"),
)


class VSCodeSettingManifestError(Exception):
    """A channel's settings file that cannot be parsed as JSON."""


def sync_vscode_setting_manifest(*, enabled: bool = True) -> None:
    """Write the managed settings keys to both channels, or remove them.

    ``enabled`` false is the cleanup path: only the managed keys go, so any
    unrelated setting survives, and a settings file left holding nothing is
    deleted. A file whose content cannot be parsed as JSON is reported by
    raising :class:`VSCodeSettingManifestError` naming its path.
    """
    for settings_path in _settings_paths():
        _sync_channel(settings_path, enabled=enabled)


def _settings_paths() -> tuple[Path, ...]:
    """Return the settings file of every VS Code channel.

    An unset application-data directory means this host has no VS Code settings
    below it, so the answer is empty rather than a path invented from nowhere.
    """
    app_data = os.environ.get("APPDATA")
    if not bool(app_data):
        return ()
    return tuple(Path(app_data) / channel / _SETTINGS_FILE for channel in _CHANNELS)


def _sync_channel(settings_path: Path, *, enabled: bool) -> None:
    """Converge one channel's settings file."""
    # WHY: the settings directory and file below %APPDATA% are Windows state, so
    # a run on another host has none to converge and must not create or delete
    # files below a directory it does not own.
    if sys.platform != "win32":
        return
    if enabled:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings = _settings_object(settings_path)
    if enabled:
        for key, value in _MANAGED:
            settings[key] = value
    else:
        for key, _value in _MANAGED:
            settings.pop(key, None)
    if not settings:
        if settings_path.exists():
            settings_path.unlink()
        return
    jsonio.write_atomic(settings_path, settings)


def _settings_object(settings_path: Path) -> dict[str, JSON]:
    """Return the settings ``settings_path`` holds, empty when it holds none.

    Blank content is an empty object, and so is a document that is not an
    object, which the original could not index by a settings key either.
    """
    if not settings_path.exists():
        return {}
    raw = settings_path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        parsed = jsonio.loads(raw, source=str(settings_path))
    except ValueError as error:
        raise VSCodeSettingManifestError(
            f"Failed to parse VS Code settings JSON at '{settings_path}'."
        ) from error
    if not isinstance(parsed, Mapping):
        return {}
    return dict(cast("Mapping[str, JSON]", parsed))

"""Converge the user-scope registry state: autostart, tray icons, and PATH.

All three settings live in the registry, so the work is one declaration per app
plus the same two registry writes. ``_import_windows`` keeps the module
importable on a POSIX host, where the tests run and where the calls fail loudly
instead of pretending to succeed.
"""

import importlib
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from nucleus.core import output
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "App",
    "Apps",
    "RegistryError",
    "converge_autostart",
    "converge_menu_bar",
    "converge_path",
    "read_apps",
)

"""The Run key every autostart entry lives under."""
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

"""The Startup folder a fallback autostart entry is written to."""
_STARTUP = ("Microsoft", "Windows", "Start Menu", "Programs", "Startup")

"""The user PATH variable, which is written as an expandable string."""
_USER_ENVIRONMENT_KEY = "Environment"


class RegistryError(RuntimeError):
    """The registry could not be read or written."""


@dataclass(frozen=True, slots=True)
class App:
    """One registry-declared app and the state it should reach."""

    name: str
    """The app key from ``apps.json``."""

    autostart: bool
    """Whether the app starts with the session."""

    command: str
    """The command the autostart entry runs; empty when the app has none."""

    visible: bool | None
    """The declared tray-icon visibility, or ``None`` when the app has none."""

    icon_show: Mapping[str, object] | None
    """The registry write that shows the tray icon, when the app ships one."""

    icon_hide: Mapping[str, object] | None
    """The registry write that hides the tray icon, when the app ships one."""


@dataclass(frozen=True, slots=True)
class Apps:
    """The ``apps.json`` entries for one host."""

    entries: tuple[App, ...]
    """Every declared Windows app."""

    def find(self, name: str) -> App | None:
        """Return the app called ``name``, when it is declared."""
        for entry in self.entries:
            if entry.name == name:
                return entry
        return None


def read_apps(registry: Mapping[str, object]) -> Apps:
    """Return the Windows apps ``registry`` declares for ``host``.

    Raises:
        RegistryError: When an entry is malformed, so a typo never reads as an
            absent app.
    """
    applications = registry.get("apps")
    if not isinstance(applications, dict):
        raise RegistryError("apps.json declares no apps object")
    applications = cast("Mapping[str, object]", applications)
    entries: list[App] = []
    for name, value in sorted(applications.items()):
        if not isinstance(value, dict):
            raise RegistryError(f"apps.{name} must be an object")
        entry = cast("Mapping[str, object]", value)
        windows = entry.get("windows")
        if not isinstance(windows, dict):
            continue
        windows = cast("Mapping[str, object]", windows)
        entries.append(
            App(
                name=name,
                autostart=windows.get("autostart") is True,
                command=_text(windows.get("command")),
                visible=_visibility(windows.get("statusIcon")),
                icon_show=_object(windows.get("iconVisibleValue")),
                icon_hide=_object(windows.get("iconHiddenValue")),
            )
        )
    return Apps(entries=tuple(entries))


def _text(value: object) -> str:
    """Return ``value`` when it is a string, and the empty string otherwise."""
    return value if isinstance(value, str) else ""


def _object(value: object) -> Mapping[str, object] | None:
    """Return ``value`` when it is an object, and ``None`` otherwise."""
    return cast("Mapping[str, object]", value) if isinstance(value, dict) else None


def _visibility(status: object) -> bool | None:
    """Return the declared icon visibility, or ``None`` when undeclared."""
    if not isinstance(status, dict):
        return None
    visible = cast("Mapping[str, object]", status).get("visible")
    return visible if isinstance(visible, bool) else None


def converge_autostart(
    apps: Apps,
    *,
    enabled: bool,
    startup: Path | None,
    environ: Mapping[str, str],
    run: Callable[..., object] | None = None,
) -> tuple[str, ...]:
    """Write or remove one autostart entry per app, returning the names changed.

    An app whose declared command is empty is skipped: a Run entry with no
    command would start nothing and hide the gap.
    """
    # A declaration with no command cannot form a Run entry, so it is reported
    # rather than written as an empty string.
    changed: list[str] = []
    for app in apps.entries:
        if not enabled or not app.autostart:
            if _remove_run(app.name, run):
                changed.append(app.name)
            if startup is not None:
                _remove_shortcut(app.name, startup, environ, run)
            continue
        if not app.command:
            _report(app.name, None, "declares no autostart command; leaving unset")
            continue
        _write_run(app.name, app.command, run)
        changed.append(app.name)
    return tuple(changed)


def converge_menu_bar(
    apps: Apps,
    *,
    enabled: bool,
    run: Callable[..., object] | None = None,
) -> tuple[str, ...]:
    """Set each app's tray-icon preference, returning the names changed.

    Visibility is the AND of the app setting and the OS setting, so the app's
    setting is always written rather than cleared.
    """
    changed: list[str] = []
    for app in apps.entries:
        wanted = app.visible if enabled else None
        write = app.icon_show if wanted else app.icon_hide
        if write is None:
            continue
        _write_registry(write, run)
        changed.append(app.name)
    return tuple(changed)


def converge_path(
    directories: Sequence[str],
    *,
    environ: Mapping[str, str],
    run: Callable[..., object] | None = None,
) -> str:
    """Replace the managed portion of the user PATH, returning the new value.

    Only the declared directories are managed; every entry the user added by
    hand is kept, because dropping it would silently break their tooling.
    """
    current = _read_user_path(run)
    managed = {_expand(entry, environ) for entry in directories}
    kept = [
        entry
        for entry in current.split(";")
        if entry and _expand(entry, environ) not in managed and entry not in directories
    ]
    updated = ";".join([*directories, *kept])
    _write_user_path(updated, run)
    return updated


def _expand(value: str, environ: Mapping[str, str]) -> str:
    """Expand the ``%VAR%`` forms a registry value may carry."""
    expanded = value
    for name, replacement in environ.items():
        expanded = expanded.replace(f"%{name}%", replacement)
    return expanded


def _import_windows() -> Any:
    """Return the ``winreg`` module.

    Raises:
        RegistryError: On a host without the registry, so a call there fails
            instead of reporting success.
    """
    if sys.platform != "win32":
        raise RegistryError("the registry is only available on Windows")
    return cast(Any, importlib.import_module("winreg"))


def _read_user_path(run: Callable[..., object] | None) -> str:
    """Return the stored user PATH, or the empty string when it is unset."""
    if run is not None:
        result = run("read-user-path")
        return result if isinstance(result, str) else ""
    winreg = _import_windows()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _USER_ENVIRONMENT_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "Path")
            return value if isinstance(value, str) else ""
    except FileNotFoundError:
        return ""


def _write_user_path(value: str, run: Callable[..., object] | None) -> None:
    """Store the user PATH as an expandable string."""
    if run is not None:
        run("write-user-path", value)
        return
    winreg = _import_windows()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        _USER_ENVIRONMENT_KEY,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)


def _remove_run(name: str, run: Callable[..., object] | None) -> bool:
    """Remove one Run entry, returning whether it existed."""
    if run is not None:
        return bool(run("remove-run", name))
    winreg = _import_windows()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _RUN_KEY,
            0,
            winreg.KEY_ALL_ACCESS,
        ) as key:
            winreg.DeleteValue(key, name)
            return True
    except FileNotFoundError:
        return False


def _write_run(name: str, command: str, run: Callable[..., object] | None) -> None:
    """Write one Run entry."""
    if run is not None:
        run("write-run", name, command)
        return
    winreg = _import_windows()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        _RUN_KEY,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)


def _remove_shortcut(
    name: str,
    startup: Path,
    environ: Mapping[str, str],
    run: Callable[..., object] | None,
) -> None:
    """Remove an app-shipped Startup shortcut, so only this mechanism remains."""
    profile = environ.get("APPDATA")
    if not profile:
        raise RegistryError("APPDATA is unset, so the Startup folder is unknown")
    shortcut = Path(profile).joinpath(*_STARTUP) / f"{name}.lnk"
    if not shortcut.exists():
        return
    if run is not None:
        run("remove-shortcut", str(shortcut))
        return
    shortcut.unlink()


def _write_registry(
    declaration: Mapping[str, object], run: Callable[..., object] | None
) -> None:
    """Apply one ``{hive, key, name, value}`` registry write.

    Raises:
        RegistryError: When the declaration is incomplete.
    """
    hive = declaration.get("hive")
    key = declaration.get("key")
    name = declaration.get("name")
    value = declaration.get("value")
    if (
        not isinstance(hive, str)
        or not isinstance(key, str)
        or not isinstance(name, str)
    ):
        raise RegistryError(f"incomplete registry write: {declaration}")
    if run is not None:
        run("write-registry", hive, key, name, value)
        return
    winreg = _import_windows()
    root = getattr(winreg, hive, None)
    if root is None:
        raise RegistryError(f"unknown registry hive: {hive}")
    with winreg.CreateKeyEx(root, key, 0, winreg.KEY_SET_VALUE) as handle:
        winreg.SetValueEx(handle, name, 0, winreg.REG_DWORD, value)


def _report(command: str, level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

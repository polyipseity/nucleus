"""Tests for the user-scope registry convergence.

Every registry write is injected, so a test proves the declaration the port
builds without owning a registry hive.
"""

import pathlib

import pytest

from nucleus_windows import user_state

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""A registry with one app that autostarts, one that hides its icon, one that shows it."""
_REGISTRY = {
    "apps": {
        "obsidian": {
            "windows": {
                "autostart": True,
                "command": '"%LOCALAPPDATA%\\Obsidian\\Obsidian.exe"',
                "statusIcon": {"visible": True},
                "iconVisibleValue": {
                    "hive": "HKEY_CURRENT_USER",
                    "key": "K",
                    "name": "V",
                    "value": 1,
                },
                "iconHiddenValue": {
                    "hive": "HKEY_CURRENT_USER",
                    "key": "K",
                    "name": "V",
                    "value": 0,
                },
            }
        },
        "picard": {"windows": {"autostart": False}},
        "only-mac": {"macos": {"autostart": True}},
    }
}


class _Recorder:
    """Record every call the port makes instead of touching a registry."""

    def __init__(self) -> None:
        """Start with no recorded call."""
        self.calls: list[tuple[object, ...]] = []

    def __call__(self, *arguments: object) -> object:
        """Record one call and answer as the platform would."""
        self.calls.append(arguments)
        if arguments[:1] == ("remove-run",):
            return False
        if arguments[:1] == ("read-user-path",):
            return r"%USERPROFILE%\.cargo\bin;C:\tools"
        return None


def test_only_windows_apps_are_read() -> None:
    """An app with no Windows block is not a Windows app."""
    apps = user_state.read_apps(_REGISTRY)
    assert [app.name for app in apps.entries] == ["obsidian", "picard"]
    assert apps.find("only-mac") is None


def test_an_enabled_app_writes_one_run_entry() -> None:
    """Autostart is one Run value naming the declared command."""
    recorder = _Recorder()
    apps = user_state.read_apps(_REGISTRY)
    changed = user_state.converge_autostart(
        apps, enabled=True, startup=None, environ={}, run=recorder
    )
    assert changed == ("obsidian",)
    obsidian = apps.find("obsidian")
    assert obsidian is not None
    assert ("write-run", "obsidian", obsidian.command) in recorder.calls
    assert ("write-run", "picard", "") not in recorder.calls


def test_a_disabled_app_removes_its_run_entry() -> None:
    """Turning autostart off removes the entry rather than leaving it stale."""
    recorder = _Recorder()
    apps = user_state.read_apps(_REGISTRY)
    user_state.converge_autostart(
        apps, enabled=False, startup=None, environ={}, run=recorder
    )
    assert ("remove-run", "obsidian") in recorder.calls
    assert ("remove-run", "picard") in recorder.calls


def test_an_app_without_a_command_is_reported() -> None:
    """An empty command is named, so the gap is visible in the apply output."""
    recorder = _Recorder()
    registry = {"apps": {"bare": {"windows": {"autostart": True, "command": ""}}}}
    changed = user_state.converge_autostart(
        user_state.read_apps(registry),
        enabled=True,
        startup=pathlib.Path("/startup"),
        environ={},
        run=recorder,
    )
    assert changed == ()
    assert recorder.calls == []


def test_a_startup_shortcut_is_removed_when_disabling(tmp_path: pathlib.Path) -> None:
    """An app-shipped shortcut is dropped so only this mechanism remains."""
    appdata = tmp_path / "appdata"
    startup = appdata.joinpath(*user_state._STARTUP)
    startup.mkdir(parents=True)
    (startup / "obsidian.lnk").write_text("shortcut")
    recorder = _Recorder()
    user_state.converge_autostart(
        user_state.read_apps(_REGISTRY),
        enabled=False,
        startup=startup,
        environ={"APPDATA": str(appdata)},
        run=recorder,
    )
    assert ("remove-shortcut", str(startup / "obsidian.lnk")) in recorder.calls


def test_menu_bar_writes_the_declared_side() -> None:
    """Visibility picks one of the two declared registry writes."""
    shown = _Recorder()
    apps = user_state.read_apps(_REGISTRY)
    assert user_state.converge_menu_bar(apps, enabled=True, run=shown) == ("obsidian",)
    assert shown.calls == [("write-registry", "HKEY_CURRENT_USER", "K", "V", 1)]
    hidden = _Recorder()
    user_state.converge_menu_bar(apps, enabled=False, run=hidden)
    assert hidden.calls == [("write-registry", "HKEY_CURRENT_USER", "K", "V", 0)]


def test_an_app_without_a_tray_setting_is_skipped() -> None:
    """No statusIcon declaration means no write, not a default one."""
    recorder = _Recorder()
    registry = {"apps": {"bare": {"windows": {"autostart": False}}}}
    assert (
        user_state.converge_menu_bar(
            user_state.read_apps(registry), enabled=True, run=recorder
        )
        == ()
    )
    assert recorder.calls == []


def test_the_path_keeps_entries_the_user_added() -> None:
    """Only the managed directories are replaced; the rest survive."""
    recorder = _Recorder()
    updated = user_state.converge_path(
        (r"%USERPROFILE%\.bun\bin", r"%USERPROFILE%\.local\bin"),
        environ={"USERPROFILE": r"C:\Users\poly"},
        run=recorder,
    )
    entries = updated.split(";")
    assert entries[:2] == [r"%USERPROFILE%\.bun\bin", r"%USERPROFILE%\.local\bin"]
    assert r"C:\tools" in entries
    assert entries.count(r"C:\tools") == 1
    assert ("write-user-path", updated) in recorder.calls


def test_a_repeated_path_convergence_does_not_duplicate() -> None:
    """The managed prefix replaces itself, so the value stays stable."""

    class _Stable(_Recorder):
        """A recorder whose read answers the last written value."""

        def __call__(self, *arguments: object) -> object:
            """Answer with the previously written value."""
            if arguments[:1] == ("read-user-path",) and self.calls:
                for call in reversed(self.calls):
                    if call[:1] == ("write-user-path",):
                        return call[1]
            if arguments[:1] == ("read-user-path",):
                return ""
            return super().__call__(*arguments)

    recorder = _Stable()
    environ = {"USERPROFILE": r"C:\Users\poly"}
    first = user_state.converge_path(
        (r"%USERPROFILE%\.bun\bin",), environ=environ, run=recorder
    )
    second = user_state.converge_path(
        (r"%USERPROFILE%\.bun\bin",), environ=environ, run=recorder
    )
    assert first == second


def test_the_registry_is_refused_off_windows(tmp_path: pathlib.Path) -> None:
    """A POSIX host cannot silently succeed at a registry write."""
    apps = user_state.read_apps(_REGISTRY)
    with pytest.raises(user_state.RegistryError, match="only available on Windows"):
        user_state.converge_menu_bar(apps, enabled=True)


def test_a_malformed_app_is_named() -> None:
    """A typo in the registry is an error, not an absent app."""
    with pytest.raises(user_state.RegistryError, match="must be an object"):
        user_state.read_apps({"apps": {"broken": True}})


def test_a_registry_without_apps_is_an_error() -> None:
    """A registry with no apps object cannot converge anything."""
    with pytest.raises(user_state.RegistryError, match="no apps object"):
        user_state.read_apps({})

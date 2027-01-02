"""Tests for the menu-bar icon convergence and its three write kinds."""

import types
from pathlib import Path

import pytest

from nucleus.core import jsonio, stream
from nucleus_integrations import console, menu_bar

"""Public API of this test module (empty)."""
__all__ = ()


def _registry(path: Path, entries: dict[str, jsonio.JSON]) -> Path:
    """Write a registry document and return its root."""
    source = path / "src/nucleus_integrations/apps.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(jsonio.dumps(entries), encoding="utf-8")
    return path


def _manual_entry(name: str) -> dict[str, jsonio.JSON]:
    """Return one app whose icon only a person can set."""
    return {
        "displayName": name,
        "hosts": {"MacBook": {"statusIcon": {"kind": "manual", "iconVisible": True}}},
    }


def _defaults_entry(*, visible: bool) -> dict[str, jsonio.JSON]:
    """Return one app whose icon is a ``defaults`` key in its own domain."""
    return {
        "displayName": "Demo",
        "hosts": {
            "MacBook": {
                "statusIcon": {
                    "kind": "macos-defaults-key",
                    "domain": "com.example.demo",
                    "key": "ShowIcon",
                    "valueType": "bool",
                    "iconVisible": visible,
                    "iconVisibleValue": True,
                    "iconHiddenValue": False,
                }
            }
        },
    }


class _Recorder:
    """Record each ``defaults`` write and answer reads with a chosen value."""

    def __init__(self, current: str | None = None) -> None:
        """Record the value a read should answer with."""
        self.calls: list[tuple[str, ...]] = []
        self.current = current

    def __call__(self, argv: tuple[str, ...], **_: object) -> object:
        """Record one invocation and answer it plausibly."""
        self.calls.append(argv)
        if "read" in argv:
            return _Completed(0 if self.current is not None else 1, self.current or "")
        return _Completed(0)


class _Completed:
    """A stand-in for a finished subprocess."""

    def __init__(self, returncode: int, stdout: str = "") -> None:
        """Record the exit status and output the caller should see."""
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def test_only_entries_with_a_status_icon_are_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app that declares no icon is not a menu-bar entry."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(
        tmp_path,
        {
            "$schema": "./apps.schema.json",
            "shown": _defaults_entry(visible=True),
            "plain": {"displayName": "Plain", "hosts": {"MacBook": {"kind": "manual"}}},
            "gone": {
                "displayName": "Gone",
                "hosts": {"MacBook": {"type": "omitted"}},
            },
        },
    )

    assert [entry["key"] for entry in menu_bar.load(root)] == ["shown"]


def test_converge_writes_the_visible_value_as_the_console_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write names the declared domain and value, never a default."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda **_: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.stream, "run", recorder)
    entry = menu_bar.load(_registry(tmp_path, {"demo": _defaults_entry(visible=True)}))[
        0
    ]

    menu_bar.converge(entry, root=tmp_path)

    assert any(
        "write" in argv and "com.example.demo" in argv and "-bool" in argv
        for argv in recorder.calls
    )
    written = next(argv for argv in recorder.calls if "write" in argv)
    assert written[-1] == "true"


def test_a_hidden_icon_writes_the_hidden_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hidden value comes from the declaration, not from negating it."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda **_: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.stream, "run", recorder)
    entry = menu_bar.load(
        _registry(tmp_path, {"demo": _defaults_entry(visible=False)})
    )[0]

    menu_bar.converge(entry, root=tmp_path)

    written = next(argv for argv in recorder.calls if "write" in argv)
    assert written[-1] == "false"


def test_a_manual_entry_is_reported_and_counted_as_converged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declaration with no writable preference never fails an apply."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Hand",
        "hosts": {"MacBook": {"statusIcon": {"kind": "manual", "iconVisible": True}}},
    }
    root = _registry(tmp_path, {"hand": manual})

    assert menu_bar.run(("apply",), root=root) == 0
    assert menu_bar.state(menu_bar.load(root)[0]).converged


def test_manual_menu_bar_entries_print_one_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Manual icons are listed once in one line, never one warning per app."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(
        tmp_path,
        {
            "WeChat": _manual_entry("WeChat"),
            "Parsec": _manual_entry("Parsec"),
            "Hand": _manual_entry("Hand"),
        },
    )

    assert menu_bar.run(("apply",), root=root) == 0
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if "manual" in line]
    assert len(lines) == 1
    assert lines[0].endswith(
        "[notice] 3 manual menu bar entries need setting: Hand, Parsec, WeChat"
    )
    assert "(" not in lines[0] and ";" not in lines[0]
    assert "[warning]" not in captured.out + captured.err
    assert captured.err == ""


def test_a_single_manual_menu_bar_entry_reads_as_one_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One manual icon is named with the singular noun."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(tmp_path, {"Hand": _manual_entry("Hand")})

    assert menu_bar.run(("apply",), root=root) == 0
    captured = capsys.readouterr()
    assert captured.out.endswith(
        "[notice] 1 manual menu bar entry needs setting: Hand\n"
    )
    assert captured.err == ""


def test_a_genuine_menu_bar_failure_stays_an_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A registry that cannot be read is still an error, never a notice."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")

    with pytest.raises(console.IntegrationError):
        menu_bar.run(("apply",), root=tmp_path / "missing")
    captured = capsys.readouterr()
    assert captured.err.startswith("menu-bar: error: ")
    assert captured.out == ""


def test_verify_reports_drift_only_when_a_value_is_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable preference is unknown, which is not drift."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda **_: ("demo", 501))
    root = _registry(tmp_path, {"demo": _defaults_entry(visible=True)})

    monkeypatch.setattr(menu_bar.stream, "run", _Recorder(current=None))
    assert menu_bar.run(("verify",), root=root) == 0

    monkeypatch.setattr(menu_bar.stream, "run", _Recorder(current="false"))
    assert menu_bar.run(("verify",), root=root) == 1


def test_show_overrides_the_declaration_for_one_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``show`` converges a declared-hidden entry without editing the registry."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda **_: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.stream, "run", recorder)
    root = _registry(tmp_path, {"demo": _defaults_entry(visible=False)})

    assert menu_bar.run(("show", "demo"), root=root) == 0

    written = [argv for argv in recorder.calls if "write" in argv][-1]
    assert written[-1] == "true"


def test_a_plist_kind_restarts_the_declared_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plist preference takes effect only after the owner is restarted."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    plist = {
        "displayName": "LuLu",
        "hosts": {
            "MacBook": {
                "bundleId": "com.objective-see.lulu",
                "statusIcon": {
                    "kind": "macos-plist",
                    "plistPath": "/Library/demo/preferences.plist",
                    "key": "noIconMode",
                    "valueType": "bool",
                    "iconVisible": False,
                    "iconVisibleValue": False,
                    "iconHiddenValue": True,
                },
            }
        },
    }
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.stream, "run", recorder)
    entry = menu_bar.load(_registry(tmp_path, {"lulu": plist}))[0]

    menu_bar.converge(entry, root=tmp_path)

    assert any(argv[:2] == ("/usr/bin/pkill", "-f") for argv in recorder.calls)


def _json_entry(
    path: Path, *, visible: bool, key: str = "systemTray", settings: Path | None = None
) -> dict[str, jsonio.JSON]:
    """Return one app whose icon is a key in its own JSON settings file."""
    return {
        "key": "Discord",
        "displayName": "Discord",
        "hostEntry": {
            "statusIcon": {
                "kind": "json-file-key",
                "jsonPath": str(settings if settings is not None else path),
                "key": key,
                "iconVisible": visible,
                "iconVisibleValue": True,
                "iconHiddenValue": False,
            }
        },
    }


def test_a_json_file_key_creates_the_settings_file_with_the_declared_value(
    tmp_path: Path,
) -> None:
    """A settings file that does not exist yet is created holding the key."""
    settings = tmp_path / ".config/discord/settings.json"

    menu_bar.converge(_json_entry(settings, visible=False), root=tmp_path)

    assert jsonio.read(settings) == {"systemTray": False}


def test_a_json_file_key_keeps_every_other_key_and_is_idempotent(
    tmp_path: Path,
) -> None:
    """The app's own keys survive, and a converged file is not rewritten."""
    settings = tmp_path / "settings.json"
    settings.write_text(
        jsonio.dumps({"locale": "en-US", "systemTray": True}), encoding="utf-8"
    )

    menu_bar.converge(_json_entry(settings, visible=False), root=tmp_path)

    assert jsonio.read(settings) == {"locale": "en-US", "systemTray": False}
    converged = settings.read_bytes()
    menu_bar.converge(_json_entry(settings, visible=False), root=tmp_path)
    assert settings.read_bytes() == converged


def test_a_json_file_key_expands_the_home_shortcut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``~`` path is the user's home, never a directory named after the tilde."""
    # WHY both spellings: ``expanduser`` reads ``HOME`` on POSIX and
    # ``USERPROFILE`` on Windows, so one alone expands nothing there.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    entry = _json_entry(
        tmp_path / "unused",
        visible=False,
        settings=Path("~/.config/discord/settings.json"),
    )

    menu_bar.converge(entry, root=tmp_path)

    assert jsonio.read(tmp_path / ".config/discord/settings.json") == {
        "systemTray": False
    }


def test_the_icon_state_of_a_json_file_key_is_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A converged declaration verifies, and a missing file is unknown drift-free."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    settings = tmp_path / ".config/discord/settings.json"
    root = _registry(
        tmp_path,
        {
            "Discord": {
                "displayName": "Discord",
                "hosts": {
                    "MacBook": {
                        "statusIcon": {
                            "kind": "json-file-key",
                            "jsonPath": str(settings),
                            "key": "systemTray",
                            "iconVisible": False,
                            "iconVisibleValue": True,
                            "iconHiddenValue": False,
                        }
                    }
                },
            }
        },
    )
    entry = menu_bar.load(root)[0]

    assert menu_bar.state(entry).actual == "unknown"

    menu_bar.converge(entry, root=root)

    assert menu_bar.state(entry).converged
    settings.write_text(jsonio.dumps({"systemTray": True}), encoding="utf-8")
    assert not menu_bar.state(entry).converged


def test_a_json_file_key_without_its_value_is_an_error(tmp_path: Path) -> None:
    """A declaration that names no value fails instead of writing a guess."""
    entry = {
        "key": "Discord",
        "displayName": "Discord",
        "hostEntry": {
            "statusIcon": {
                "kind": "json-file-key",
                "jsonPath": str(tmp_path / "settings.json"),
                "key": "systemTray",
                "iconVisible": False,
            }
        },
    }

    with pytest.raises(menu_bar.RegistryError, match="iconHiddenValue is missing"):
        menu_bar.converge(entry, root=tmp_path)


def test_a_json_settings_file_that_is_not_an_object_is_an_error(
    tmp_path: Path,
) -> None:
    """A settings file holding an array is reported, never overwritten."""
    settings = tmp_path / "settings.json"
    settings.write_text("[]\n", encoding="utf-8")

    with pytest.raises(menu_bar.RegistryError, match="not a JSON object"):
        menu_bar.converge(_json_entry(settings, visible=False), root=tmp_path)
    assert settings.read_text(encoding="utf-8") == "[]\n"


def test_an_unknown_name_or_action_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bad action answers 2, and a bad app name answers 1."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(tmp_path, {"demo": _defaults_entry(visible=True)})

    assert menu_bar.run(("nonsense",), root=root) == 2
    assert menu_bar.run((), root=root) == 2
    assert menu_bar.run(("show", "ghost"), root=root) == 1


def test_an_unknown_app_exits_non_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unresolved app name is a failure, never a silent no-op."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Test App",
        "hosts": {"MacBook": {"statusIcon": {"kind": "manual", "iconVisible": False}}},
    }
    root = _registry(tmp_path, {"TestApp": manual})

    assert menu_bar.run(("hide", "NoSuchApp"), root=root) == 1


def test_menu_bar_queries_do_not_hide_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """Preference reads and daemon probes stay live and carry the module label."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record one child invocation and answer plausibly."""
        seen.append((argv, options))
        if "read" in argv:
            return _Completed(0, "true")
        return _Completed(0)

    monkeypatch.setattr(menu_bar.stream, "run", fake_run)
    monkeypatch.setattr(menu_bar, "_console_user", lambda **_: ("demo", 501))
    menu_bar._asuser(("/usr/bin/defaults", "read", "com.example.demo", "ShowIcon"))
    menu_bar._restart_daemon("com.example.demo")
    assert any("read" in argv for argv, _ in seen)
    assert any(argv[:2] == ("/usr/bin/pkill", "-f") for argv, _ in seen)
    for _argv, options in seen:
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "menu-bar"
        assert options["check"] is False
        assert options["input"] == ""
        assert options.get("stdio", stream.Stdio.PIPE) is not stream.Stdio.INHERIT


def test_non_root_defaults_write_pins_empty_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-root defaults write never inherits the activation terminal."""
    seen: list[dict[str, object]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record the invocation options and answer success."""
        del argv
        seen.append(options)
        return _Completed(0)

    monkeypatch.setattr(menu_bar.stream, "run", fake_run)
    menu_bar._write_defaults(
        "com.example.demo", "ShowIcon", "true", "-bool", root_user=False
    )
    assert len(seen) == 1
    assert seen[0]["input"] == ""
    assert seen[0].get("stdio", stream.Stdio.PIPE) is not stream.Stdio.INHERIT


def test_the_console_user_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The /dev/console stat answer is a hidden protocol probe."""
    monkeypatch.setattr(menu_bar, "_CONSOLE", None)
    monkeypatch.setattr(
        menu_bar.os, "stat", lambda _path: types.SimpleNamespace(st_uid=501)
    )
    seen: list[dict[str, object]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record one probe and answer the console user."""
        del argv
        seen.append(options)
        return _Completed(0, "demo\n")

    monkeypatch.setattr(menu_bar.stream, "run", fake_run)

    assert menu_bar._console_user() == ("demo", 501)
    assert seen[0]["display"] is stream.Display.HIDDEN
    assert seen[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert seen[0]["input"] == ""

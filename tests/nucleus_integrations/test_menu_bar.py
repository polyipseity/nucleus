"""Tests for the menu-bar icon convergence and its three write kinds."""

from pathlib import Path

import pytest

from nucleus.core import jsonio
from nucleus_integrations import menu_bar

"""Public API of this test module (empty)."""
__all__ = ()


def _registry(path: Path, entries: dict[str, jsonio.JSON]) -> Path:
    """Write a registry document and return its root."""
    source = path / "src/modules/apps.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(jsonio.dumps(entries), encoding="utf-8")
    return path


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
    monkeypatch.setattr(menu_bar, "_console_user", lambda: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.subprocess, "run", recorder)
    entry = menu_bar.load(_registry(tmp_path, {"demo": _defaults_entry(visible=True)}))[0]

    menu_bar.converge(entry, root=tmp_path)

    assert any(
        "write" in argv and "com.example.demo" in argv and "-bool" in argv
        for argv in recorder.calls
    )
    written = [argv for argv in recorder.calls if "write" in argv][0]
    assert written[-1] == "true"


def test_a_hidden_icon_writes_the_hidden_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hidden value comes from the declaration, not from negating it."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.subprocess, "run", recorder)
    entry = menu_bar.load(_registry(tmp_path, {"demo": _defaults_entry(visible=False)}))[
        0
    ]

    menu_bar.converge(entry, root=tmp_path)

    written = [argv for argv in recorder.calls if "write" in argv][0]
    assert written[-1] == "false"


def test_a_manual_entry_is_reported_and_counted_as_converged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declaration with no writable preference never fails an apply."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Hand",
        "hosts": {
            "MacBook": {"statusIcon": {"kind": "manual", "iconVisible": True}}
        },
    }
    root = _registry(tmp_path, {"hand": manual})

    assert menu_bar.run(("apply",), root=root) == 0
    assert menu_bar.state(menu_bar.load(root)[0]).converged


def test_verify_reports_drift_only_when_a_value_is_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable preference is unknown, which is not drift."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda: ("demo", 501))
    root = _registry(tmp_path, {"demo": _defaults_entry(visible=True)})

    monkeypatch.setattr(menu_bar.subprocess, "run", _Recorder(current=None))
    assert menu_bar.run(("verify",), root=root) == 0

    monkeypatch.setattr(menu_bar.subprocess, "run", _Recorder(current="false"))
    assert menu_bar.run(("verify",), root=root) == 1


def test_show_overrides_the_declaration_for_one_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``show`` converges a declared-hidden entry without editing the registry."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(menu_bar, "_console_user", lambda: ("demo", 501))
    recorder = _Recorder()
    monkeypatch.setattr(menu_bar.subprocess, "run", recorder)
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
    monkeypatch.setattr(menu_bar.subprocess, "run", recorder)
    entry = menu_bar.load(_registry(tmp_path, {"lulu": plist}))[0]

    menu_bar.converge(entry, root=tmp_path)

    assert any(argv[:2] == ("/usr/bin/pkill", "-f") for argv in recorder.calls)


def test_an_activation_script_is_resolved_against_the_repo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative script path is repo-relative, and a missing one is an error."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    script = tmp_path / "scripts/set-icon.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    entry = {
        "key": "Demo",
        "displayName": "Demo",
        "hostEntry": {
            "statusIcon": {
                "kind": "activation-script",
                "script": "scripts/set-icon.sh",
                "iconVisible": True,
            }
        },
    }

    menu_bar.converge(entry, root=tmp_path)

    missing = {
        "key": "Demo",
        "displayName": "Demo",
        "hostEntry": {
            "statusIcon": {
                "kind": "activation-script",
                "script": "scripts/gone.sh",
                "iconVisible": True,
            }
        },
    }
    with pytest.raises(menu_bar.RegistryError, match="not found"):
        menu_bar.converge(missing, root=tmp_path)


def test_an_unknown_name_or_action_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bad action answers 2, and a bad app name answers 1."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(tmp_path, {"demo": _defaults_entry(visible=True)})

    assert menu_bar.run(("nonsense",), root=root) == 2
    assert menu_bar.run((), root=root) == 2
    assert menu_bar.run(("show", "ghost"), root=root) == 1


def test_a_failing_activation_script_fails_the_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tray script that exits non-zero fails the run rather than reporting success."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    script = tmp_path / "src/scripts/lib/failing-tray.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    script.chmod(0o755)
    entry = {
        "key": "TestApp",
        "displayName": "TestApp",
        "hostEntry": {
            "statusIcon": {
                "kind": "activation-script",
                "script": "src/scripts/lib/failing-tray.sh",
                "iconVisible": False,
            }
        },
    }
    with pytest.raises(menu_bar.RegistryError, match="activation-script failed"):
        menu_bar.converge(entry, root=tmp_path)


def test_an_unknown_app_exits_non_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unresolved app name is a failure, never a silent no-op."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Test App",
        "hosts": {
            "MacBook": {"statusIcon": {"kind": "manual", "iconVisible": False}}
        },
    }
    root = _registry(tmp_path, {"TestApp": manual})

    assert menu_bar.run(("hide", "NoSuchApp"), root=root) == 1

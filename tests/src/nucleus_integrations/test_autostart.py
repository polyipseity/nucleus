"""Tests for the app auto-start convergence and its per-host backends."""

import plistlib
from pathlib import Path

import pytest

from nucleus.core import jsonio, stream
from nucleus_integrations import autostart, console

"""Public API of this test module (empty)."""
__all__ = ()


def _registry(path: Path, entries: dict[str, jsonio.JSON]) -> Path:
    """Write a registry document and return its root."""
    source = path / "src/nucleus_integrations/apps.json"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(jsonio.dumps(entries), encoding="utf-8")
    return path


def _entry(*, enabled: bool, kind: str = "macos-launchagent") -> dict[str, jsonio.JSON]:
    """Return one app record declaring the given per-host entry."""
    return {
        "displayName": "Demo",
        "hosts": {
            "MacBook": {
                "kind": kind,
                "autostartEnabled": enabled,
                "bundleId": "com.example.demo",
                "path": "/Applications/Demo.app",
            }
        },
    }


def test_load_keeps_only_entries_declared_for_this_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An omitted or host-absent entry never reaches the convergence loop."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(
        tmp_path,
        {
            "$schema": "./apps.schema.json",
            "kept": _entry(enabled=True),
            "omitted": {
                "displayName": "Gone",
                "hosts": {"MacBook": {"type": "omitted"}},
            },
            "elsewhere": {
                "displayName": "Only",
                "hosts": {"NixOS": {"kind": "manual"}},
            },
        },
    )

    entries = autostart.load(root)

    assert [entry["key"] for entry in entries] == ["kept"]


def test_declared_and_observed_are_separate_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declaration of false with an absent plist is converged, not drifted."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: tmp_path / "agents")
    entries = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=False)}))

    current = autostart.state(entries[0])

    assert current.declared is False
    assert current.actual == "disabled"
    assert current.drifted is False


def test_converge_writes_then_removes_the_launchagent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plist opens the bundle by id, and disabling removes it."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    agents = tmp_path / "agents"
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: agents)
    entries = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=True)}))
    entry = entries[0]

    autostart.converge(entry)

    plist = agents / "local.com.example.demo.plist"
    document = plistlib.loads(plist.read_bytes())
    assert document["ProgramArguments"] == ["/usr/bin/open", "-b", "com.example.demo"]
    assert document["RunAtLoad"] is True

    disabled = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=False)}))[0]
    autostart.converge(disabled)
    assert not plist.exists()


def test_converge_removes_an_app_owned_plist_pointing_at_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app's own agent is removed, so only this mechanism remains."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    agents = tmp_path / "agents"
    agents.mkdir()
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: agents)
    owned = agents / "com.example.demo.plist"
    owned.write_bytes(
        plistlib.dumps(
            {
                "Label": "com.example.demo",
                "ProgramArguments": ["/Applications/Demo.app/Contents/MacOS/Demo"],
            }
        )
    )
    entries = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=True)}))

    autostart.converge(entries[0])

    assert not owned.exists()


def test_converge_keeps_an_app_owned_plist_for_another_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plist whose program points elsewhere is never removed."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    agents = tmp_path / "agents"
    agents.mkdir()
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: agents)
    owned = agents / "com.example.demo.plist"
    owned.write_bytes(
        plistlib.dumps({"Label": "com.example.demo", "Program": "/usr/bin/other"})
    )
    entries = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=True)}))

    autostart.converge(entries[0])

    assert owned.exists()


def test_xdg_entry_carries_the_exec_line_and_goes_away_on_disable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The NixOS backend writes one desktop entry and removes it on disable."""
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = _registry(
        tmp_path,
        {
            "demo": {
                "displayName": "Demo",
                "hosts": {
                    "NixOS": {
                        "kind": "nixos-xdg-desktop",
                        "autostartEnabled": True,
                        "path": "/usr/bin/demo",
                    }
                },
            }
        },
    )

    autostart.converge(autostart.load(root)[0])

    entry = tmp_path / "config/autostart/nucleus-demo.desktop"
    assert "Exec=/usr/bin/demo" in entry.read_text(encoding="utf-8")

    off = _registry(
        tmp_path,
        {
            "demo": {
                "displayName": "Demo",
                "hosts": {
                    "NixOS": {
                        "kind": "nixos-xdg-desktop",
                        "autostartEnabled": False,
                        "path": "/usr/bin/demo",
                    }
                },
            }
        },
    )
    autostart.converge(autostart.load(off)[0])
    assert not entry.exists()


def test_verify_reports_drift_and_succeeds_when_converged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declaration the tree contradicts is a failure, not a warning."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: tmp_path / "agents")
    entries = autostart.load(_registry(tmp_path, {"demo": _entry(enabled=True)}))

    assert autostart.verify(entries) == 1

    autostart.converge(entries[0])

    assert autostart.verify(entries) == 0


def test_a_manual_entry_is_reported_and_never_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Declaration without a mechanism reports the instruction as a notice."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Demo",
        "hosts": {
            "MacBook": {
                "kind": "manual",
                "autostartEnabled": True,
                "approvalInstructions": "approve it by hand",
            }
        },
    }
    entries = autostart.load(_registry(tmp_path, {"demo": manual}))

    autostart.converge(entries[0])

    assert autostart.state(entries[0]).drifted is False
    captured = capsys.readouterr()
    assert captured.out.endswith("autostart: [notice] demo: approve it by hand\n")
    assert "[warning]" not in captured.out + captured.err
    assert captured.err == ""


def test_a_manual_entry_without_instructions_is_still_a_notice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A manual entry without approval text reports the fallback as a notice."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    manual = {
        "displayName": "Demo",
        "hosts": {
            "MacBook": {
                "kind": "manual",
                "autostartEnabled": True,
            }
        },
    }
    entries = autostart.load(_registry(tmp_path, {"demo": manual}))

    autostart.converge(entries[0])

    captured = capsys.readouterr()
    assert captured.out.endswith(
        "autostart: [notice] demo: manual entry, not auto-provisioned\n"
    )
    assert captured.err == ""


def test_a_registry_load_failure_stays_an_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A registry that cannot be read is still an error, never a notice."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")

    with pytest.raises(console.IntegrationError):
        autostart.run(("apply",), root=tmp_path / "missing")
    captured = capsys.readouterr()
    assert captured.err.startswith("autostart: error: ")
    assert captured.out == ""


def test_an_unknown_name_fails_rather_than_converging_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name the registry lacks is an error, never a silent no-op."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(tmp_path, {"demo": _entry(enabled=True)})

    with pytest.raises(autostart.RegistryError, match="app not found in registry"):
        autostart.resolve(autostart.load(root), ("ghost",))


def test_enable_overrides_the_declaration_for_one_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enable converges against the declared-false entry without editing it."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    agents = tmp_path / "agents"
    monkeypatch.setattr(autostart, "_launchagents_dir", lambda **_: agents)
    root = _registry(tmp_path, {"demo": _entry(enabled=False)})

    assert autostart.run(("enable", "demo"), root=root) == 0

    assert (agents / "local.com.example.demo.plist").is_file()


def test_every_action_is_reachable_and_an_unknown_one_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dispatcher names its actions and rejects anything else with status 2."""
    monkeypatch.setenv("NUCLEUS_HOST", "MacBook")
    root = _registry(tmp_path, {})

    assert autostart.run(("--nope",), root=root) == 2
    assert autostart.run((), root=root) == 2


def test_a_run_key_path_expands_before_it_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``%LOCALAPPDATA%`` path reaches reg.exe expanded, not literally."""
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\demo\AppData\Local")
    written: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_: object) -> object:
        """Record one reg.exe invocation and report success."""
        written.append(argv)
        return _Completed(0)

    monkeypatch.setattr(autostart.stream, "run", fake_run)
    entry = {
        "key": "Telegram",
        "displayName": "Telegram",
        "hostEntry": {
            "kind": "windows-run-key",
            "autostartEnabled": True,
            "path": r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe",
        },
    }

    autostart.converge(entry)

    added = [argv for argv in written if "add" in argv]
    assert len(added) == 1
    assert added[0][added[0].index("/d") + 1] == (
        r"C:\Users\demo\AppData\Local\Telegram Desktop\Telegram.exe"
    )


class _Completed:
    """A stand-in for a finished subprocess with a chosen exit status."""

    def __init__(self, returncode: int, stdout: str = "") -> None:
        """Record the exit status and output the caller should see."""
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def test_autostart_queries_are_hidden_and_writes_stay_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Registry queries are hidden probes while the Run-key writes stream."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record one child invocation and answer success."""
        seen.append((tuple(argv), options))
        return _Completed(0)

    monkeypatch.setattr(autostart.stream, "run", fake_run)
    entry = {
        "key": "Telegram",
        "displayName": "Telegram",
        "hostEntry": {
            "kind": "windows-run-key",
            "autostartEnabled": True,
            "path": r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe",
        },
    }
    assert autostart._run_value_present("Telegram") is True
    autostart._converge_run_key(entry, True)
    query = next(options for argv, options in seen if "query" in argv)
    add = next(options for argv, options in seen if "add" in argv)
    assert query["display"] is stream.Display.HIDDEN
    assert query["reason"] is stream.HiddenReason.PROTOCOL
    assert query["label"] == "autostart"
    assert query["check"] is False
    assert add["display"] is stream.Display.LIVE
    assert add["label"] == "autostart"
    assert add["check"] is False


def test_the_console_user_probe_is_hidden_and_cached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """stat and dscl are hidden probes, and one run resolves the user once."""
    monkeypatch.setattr(autostart, "_LAUNCHAGENTS_DIR", None)
    home = tmp_path / "home"
    home.mkdir()
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> _Completed:
        """Record one probe and answer the console user and their home."""
        seen.append((tuple(argv), options))
        if argv[0] == "/usr/bin/stat":
            return _Completed(0, "demo\n")
        return _Completed(0, f"NFSHomeDirectory: {home}\n")

    monkeypatch.setattr(autostart.stream, "run", fake_run)

    first = autostart._launchagents_dir()
    second = autostart._launchagents_dir()

    assert first == second == home / "Library/LaunchAgents"
    assert [argv for argv, _ in seen] == [
        ("/usr/bin/stat", "-f%Su", "/dev/console"),
        ("/usr/bin/dscl", ".", "-read", "/Users/demo", "NFSHomeDirectory"),
    ]
    for _argv, options in seen:
        assert options["display"] is stream.Display.HIDDEN
        assert options["reason"] is stream.HiddenReason.PROTOCOL
        assert options["label"] == "autostart"
        assert options["check"] is False

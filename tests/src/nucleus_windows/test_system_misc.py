"""Tests for the small Windows system steps."""

import pathlib

import pytest

from nucleus.core import process
from nucleus.core.output import Level
from nucleus_windows import scheduled_tasks, system_misc

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def _completed(argv: tuple[str, ...], returncode: int = 0) -> process.Completed:
    """Return a completed child with a fixed status."""
    return process.Completed(argv=argv, returncode=returncode, stdout="", stderr="")


def test_agent_host_shell_writes_the_wrapper(tmp_path: pathlib.Path) -> None:
    """The wrapper lands below `nucleus/bin` and exports both variables."""
    path = system_misc.agent_host_shell(tmp_path)
    assert path == tmp_path / "nucleus" / "bin" / "nucleus-agent-host-shell.ps1"
    text = path.read_text()
    assert "NUCLEUS_AGENT_SESSION=1" in text
    assert "VSCODE_AGENT=1" in text
    assert text.endswith("powershell.exe\n")


def test_agent_host_shell_is_idempotent(tmp_path: pathlib.Path) -> None:
    """Writing twice leaves the same bytes."""
    first = system_misc.agent_host_shell(tmp_path).read_text()
    second = system_misc.agent_host_shell(tmp_path).read_text()
    assert first == second


def test_no_manifest_activates_nothing(tmp_path: pathlib.Path) -> None:
    """An absent manifest is a no-op, which is the Windows default."""
    assert system_misc.terminal_activations(tmp_path) == ()


def test_an_empty_manifest_is_removed(tmp_path: pathlib.Path) -> None:
    """Comments and blank lines leave nothing to run, and the file still goes."""
    manifest = tmp_path / "nucleus" / "terminal-activations.list"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("# nothing to do\n\n")
    assert system_misc.terminal_activations(tmp_path) == ()
    assert not manifest.exists()


def test_each_listed_command_runs(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every non-comment line runs, and the manifest is removed afterwards."""
    manifest = tmp_path / "nucleus" / "terminal-activations.list"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("# heading\nfirst\n\nsecond\n")
    launched: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the launch and answer success."""
        launched.append(tuple(argv))
        return _completed(tuple(argv))

    monkeypatch.setattr(system_misc.stream, "run", run)
    assert system_misc.terminal_activations(tmp_path) == ("first", "second")
    assert [argv[-1] for argv in launched] == ["first", "second"]
    assert not manifest.exists()
    out = capsys.readouterr().out
    assert "nucleus-system: 2 terminal-context activation(s)\n" in out
    assert "running" not in out


def test_a_failing_activation_is_a_warning_not_an_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing command does not stop the ones after it."""
    manifest = tmp_path / "nucleus" / "terminal-activations.list"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("fails\nsucceeds\n")
    warnings: list[str] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Answer a failure for the first command and success after."""
        return _completed(tuple(argv), 1 if argv[-1] == "fails" else 0)

    monkeypatch.setattr(system_misc.stream, "run", run)
    monkeypatch.setattr(
        system_misc,
        "_emit",
        lambda _c, m, level=None: (
            warnings.append(m) if level is Level.WARNING else None
        ),
    )
    assert system_misc.terminal_activations(tmp_path) == ("fails", "succeeds")
    assert len(warnings) == 1
    assert "command exited with error (continuing)" in warnings[0]


def test_ensure_log_dir_creates_both_roots(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each declared subdirectory is created under system and user."""
    services = tmp_path / "services.json"
    services.write_text(
        '{"camilladsp": {"logging": {"dirs": {"system": ["camilladsp"],'
        ' "user": ["camilladsp", "extra"]}}}}'
    )
    monkeypatch.setattr(
        system_misc.log_management, "system_log_dir", lambda _r: tmp_path / "s"
    )
    monkeypatch.setattr(
        system_misc.log_management, "log_dir", lambda _r: tmp_path / "u"
    )
    created = system_misc.ensure_log_dir(services, tmp_path)
    assert (tmp_path / "s" / "camilladsp").is_dir()
    assert (tmp_path / "u" / "camilladsp").is_dir()
    assert (tmp_path / "u" / "extra").is_dir()
    assert len(created) == 3


def test_ensure_log_dir_ignores_a_service_without_dirs(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A service that declares no directories creates none."""
    services = tmp_path / "services.json"
    services.write_text('{"quiet": {"command": "x"}}')
    monkeypatch.setattr(
        system_misc.log_management, "system_log_dir", lambda _r: tmp_path / "s"
    )
    monkeypatch.setattr(
        system_misc.log_management, "log_dir", lambda _r: tmp_path / "u"
    )
    assert system_misc.ensure_log_dir(services, tmp_path) == ()


def test_disabled_removes_the_task(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disabled sync removes the task when it is present."""
    unregistered: list[str] = []
    monkeypatch.setattr(scheduled_tasks, "exists", lambda _name, **kwargs: True)
    monkeypatch.setattr(
        scheduled_tasks, "unregister", lambda name, **kwargs: unregistered.append(name)
    )
    assert system_misc.replica_sync_scheduled_task(tmp_path, enabled=False) is False
    assert unregistered == [system_misc._REPLICA_TASK]


def test_disabled_absent_task_removes_nothing(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task that is already gone needs no removal."""
    unregistered: list[str] = []
    monkeypatch.setattr(scheduled_tasks, "exists", lambda _name, **kwargs: False)
    monkeypatch.setattr(
        scheduled_tasks, "unregister", lambda name, **kwargs: unregistered.append(name)
    )
    assert system_misc.replica_sync_scheduled_task(tmp_path, enabled=False) is False
    assert unregistered == []


def test_enabled_without_the_handover_warns(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registration is DSC's, so a missing handover is a warning."""
    warnings: list[str] = []
    monkeypatch.setattr(system_misc, "_emit", lambda _c, m, _l=None: warnings.append(m))
    assert system_misc.replica_sync_scheduled_task(tmp_path, enabled=True) is False
    assert len(warnings) == 1
    assert "cloud sync handover not found at" in warnings[0]


def test_enabled_with_the_handover_agrees(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the handover present the sync defers to DSC."""
    handover = tmp_path / "src" / "nucleus_utils" / "shell" / "python-handover.ps1"
    handover.parent.mkdir(parents=True)
    handover.write_text("")
    messages: list[str] = []
    monkeypatch.setattr(system_misc, "_emit", lambda _c, m, _l=None: messages.append(m))
    assert system_misc.replica_sync_scheduled_task(tmp_path, enabled=True) is True
    assert messages == ["task registration delegated to DSC (scheduler-user.dsc.yml)"]

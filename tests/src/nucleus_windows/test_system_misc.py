"""Tests for the small Windows system steps."""

import pathlib

import pytest

from nucleus_windows import scheduled_tasks, system_misc

"""Public API of this module."""
__all__: tuple[str, ...] = ()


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

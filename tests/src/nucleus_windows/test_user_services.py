"""Tests for the per-user Windows services converged as scheduled tasks."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus_windows import user_services

"""This module exports no public names."""
__all__: tuple[str, ...] = ()


def _autoconfig_argument(
    repo_root: Path, binary: Path, log_file: Path, state_file: Path
) -> str:
    """Return the task argument the supervisor registers, spelled out in full."""
    handover = repo_root / "src" / "nucleus_utils" / "shell" / "python-handover.ps1"
    return (
        '-NoLogo -ExecutionPolicy Bypass -Command ". '
        f"'{handover}'; "
        "Invoke-NucleusPythonHandover -Command 'camilladsp-autoconfig' "
        f"-Module 'nucleus_windows.script_entries' -RepoRoot '{repo_root}' "
        f"-Arguments @('-CamillaDSPBin','{binary}','-Port','1234',"
        f"'-LogFile','{log_file}','-StateFile','{state_file}')\""
    )


def _serve(tmp_path: Path) -> tuple[Path, Path]:
    """Return the log file and state file the supervisor task is given."""
    return tmp_path / "combined.log", tmp_path / "statefile.yml"


class _Tasks:
    """A scheduling double recording every operation it is asked for."""

    def __init__(
        self, registered: Sequence[str] = (), *, running: bool = False
    ) -> None:
        """Record ``registered`` as present and whether it is running."""
        self.registered = set(registered)
        self.running = running
        self.calls: list[tuple[str, ...]] = []

    def existing(self, name: str, **kwargs: object) -> user_services.TaskState | None:
        """Return the state of ``name``, or ``None`` when absent."""
        if name not in self.registered:
            return None
        return user_services.TaskState(running=self.running)

    def unregister(self, name: str, **kwargs: object) -> None:
        """Remove ``name`` and record the call."""
        self.registered.discard(name)
        self.calls.append(("unregister", name))

    def register(
        self, name: str, execute: str, argument: str, **kwargs: object
    ) -> None:
        """Add ``name`` and record the call."""
        self.registered.add(name)
        self.calls.append(("register", name, execute, argument))

    def restart(self, name: str, **kwargs: object) -> None:
        """Record a restart of ``name``."""
        self.calls.append(("restart", name))


@pytest.fixture(name="tasks")
def fixture_tasks() -> _Tasks:
    """Return an empty scheduling double."""
    return _Tasks()


def test_disabling_removes_the_registered_task(
    tasks: _Tasks, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled service unregisters its task and says so."""
    tasks.registered.add("NucleusCamillaDSP")
    home = Path("/home/u")
    user_services.camilladsp_service(
        enabled=False,
        tasks=tasks,
        home=home,
        port=1234,
        log_file=Path("/l"),
        state_file=Path("/s"),
        repo_root=Path("/repo"),
    )
    assert tasks.calls == [("unregister", "NucleusCamillaDSP")]
    assert capsys.readouterr().out == (
        "camilladsp: [notice] removed scheduled task 'NucleusCamillaDSP' (disabled)\n"
    )


def test_disabling_an_absent_task_is_quiet(
    tasks: _Tasks, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing registered means nothing to remove and nothing to report."""
    user_services.camilladsp_service(
        enabled=False,
        tasks=tasks,
        home=Path("/home/u"),
        port=1234,
        log_file=Path("/l"),
        state_file=Path("/s"),
        repo_root=Path("/repo"),
    )
    assert tasks.calls == []
    assert capsys.readouterr().out == ""


def test_enabling_without_the_binary_names_the_setup(
    tasks: _Tasks, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing binary is reported as the setup that has not run."""
    user_services.camilladsp_service(
        enabled=True,
        tasks=tasks,
        home=Path("/home/u"),
        port=1234,
        log_file=Path("/l"),
        state_file=Path("/s"),
        repo_root=Path("/repo"),
    )
    assert tasks.calls == []
    assert "binary not found" in capsys.readouterr().out


def test_enabling_with_the_binary_registers_it(
    tasks: _Tasks, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present binary registers the task under its stable name."""
    binary = tmp_path / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    log_file, state_file = _serve(tmp_path)
    user_services.camilladsp_service(
        enabled=True,
        tasks=tasks,
        home=tmp_path,
        port=1234,
        log_file=log_file,
        state_file=state_file,
        repo_root=tmp_path,
    )
    assert tasks.calls == [
        (
            "register",
            "NucleusCamillaDSP",
            "pwsh.exe",
            _autoconfig_argument(tmp_path, binary, log_file, state_file),
        )
    ]
    assert state_file.parent.is_dir()
    assert "registered scheduled task" in capsys.readouterr().out


def test_a_running_task_is_restarted_after_reregistration(
    tasks: _Tasks, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reregistering kills the live instance, so a running task restarts."""
    binary = tmp_path / ".local" / "bin" / "camilladsp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    tasks.registered.add("NucleusCamillaDSP")
    tasks.running = True
    log_file, state_file = _serve(tmp_path)
    user_services.camilladsp_service(
        enabled=True,
        tasks=tasks,
        home=tmp_path,
        port=1234,
        log_file=log_file,
        state_file=state_file,
        repo_root=tmp_path,
    )
    assert tasks.calls == [
        ("unregister", "NucleusCamillaDSP"),
        (
            "register",
            "NucleusCamillaDSP",
            "pwsh.exe",
            _autoconfig_argument(tmp_path, binary, log_file, state_file),
        ),
        ("restart", "NucleusCamillaDSP"),
    ]
    out = capsys.readouterr().out
    assert "restarted scheduled task 'NucleusCamillaDSP'" in out
    assert "restarted running" not in out


def test_the_gui_enable_path_delegates_registration(
    tasks: _Tasks, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Enabling a DSC-owned task only confirms the binary and names DSC."""
    binary = (
        tmp_path / ".local" / "bin" / "camillagui_backend" / "camillagui_backend.exe"
    )
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    user_services.camilladsp_gui_service(enabled=True, tasks=tasks, home=tmp_path)
    assert tasks.calls == []
    assert "delegated to DSC" in capsys.readouterr().out


def test_the_heartbeat_registers_the_stream_splitting_entry_point(
    tasks: _Tasks, tmp_path: Path
) -> None:
    """The task action names the entry point that splits the two streams."""
    user_services.camilladsp_heartbeat_service(
        enabled=True,
        tasks=tasks,
        repo_root=tmp_path,
        port=1234,
        config_file=tmp_path / "config.yml",
        stdout_log=tmp_path / "stdout.log",
        stderr_log=tmp_path / "stderr.log",
    )
    handover = tmp_path / "src" / "nucleus_utils" / "shell" / "python-handover.ps1"
    # WHY str(): the paths reach PowerShell as the host spells them, so a
    # Windows run of this suite must expect backslashes.
    arguments = ",".join(
        f"'{path}'"
        for path in (
            tmp_path,
            1234,
            tmp_path / "config.yml",
            tmp_path / "stdout.log",
            tmp_path / "stderr.log",
        )
    )
    assert tasks.calls == [
        (
            "register",
            "NucleusCamillaDSPHeartbeat",
            "pwsh.exe",
            (
                '-NoLogo -ExecutionPolicy Bypass -Command ". '
                f"'{handover}'; "
                "Invoke-NucleusPythonHandover -Command 'camilladsp-heartbeat' "
                f"-Module 'nucleus_windows.script_entries' -RepoRoot '{tmp_path}' "
                f'-Arguments @({arguments})"'
            ),
        )
    ]


def test_the_heartbeat_disable_path_registers_nothing(tasks: _Tasks) -> None:
    """A disabled heartbeat removes its task and names no entry point."""
    user_services.camilladsp_heartbeat_service(
        enabled=False,
        tasks=tasks,
        repo_root=Path("/repo"),
        port=1234,
        config_file=Path("/config.yml"),
        stdout_log=Path("/stdout.log"),
        stderr_log=Path("/stderr.log"),
    )
    assert tasks.calls == []


def test_discord_links_its_config_before_probing_the_binary(
    tasks: _Tasks, capsys: pytest.CaptureFixture[str]
) -> None:
    """The config link is unconditional; only the binary probe can skip."""
    deployed: list[str] = []
    user_services.discord_music_rpc(
        enabled=True,
        tasks=tasks,
        deploy=lambda: deployed.append("config.yaml"),
        on_path=lambda _: False,
    )
    assert deployed == ["config.yaml"]
    assert "binary not found in PATH" in capsys.readouterr().out


def test_the_services_document_supplies_the_port(tmp_path: Path) -> None:
    """The declared WebSocket port wins over the default."""
    document = tmp_path / "services.json"
    document.write_text('{"camilladsp": {"network": {"websocket": {"port": 4321}}}}')
    assert user_services.port_from_services(document) == 4321


def test_an_undefinable_port_takes_the_default(tmp_path: Path) -> None:
    """A missing document cannot name a port, so the default answers."""
    assert user_services.port_from_services(tmp_path / "absent.json") == 1234


def test_a_document_without_a_port_takes_the_default(tmp_path: Path) -> None:
    """An absent websocket port is not a failure; the default port answers."""
    document = tmp_path / "services.json"
    document.write_text('{"camilladsp": {"network": {"websocket": {}}}}')
    assert user_services.port_from_services(document) == 1234


def test_a_malformed_port_is_a_hard_error(tmp_path: Path) -> None:
    """A declared port that is not a valid TCP port fails instead of defaulting."""
    document = tmp_path / "services.json"
    for port in ('"4321"', 0, 65536, "true"):
        document.write_text(
            f'{{"camilladsp": {{"network": {{"websocket": {{"port": {port}}}}}}}}}'
        )
        with pytest.raises(ValueError, match="malformed camilladsp websocket port"):
            user_services.port_from_services(document)


def test_a_non_object_services_document_is_a_hard_error(tmp_path: Path) -> None:
    """A document that is not an object is malformed rather than absent."""
    document = tmp_path / "services.json"
    document.write_text("[]")
    with pytest.raises(TypeError, match="is not an object"):
        user_services.port_from_services(document)


def test_a_non_object_path_in_the_services_document_is_a_hard_error(
    tmp_path: Path,
) -> None:
    """A present object that is not an object is malformed rather than absent."""
    document = tmp_path / "services.json"
    document.write_text('{"camilladsp": []}')
    with pytest.raises(TypeError, match="non-object"):
        user_services.port_from_services(document)

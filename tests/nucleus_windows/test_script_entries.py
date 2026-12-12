"""Pin the four scheduled-task and service entry points and their exit codes.

Each case drives one behaviour of one entry point: the child it starts, the
files it appends to, the values it publishes, and the status a task scheduler
records. The PowerShell originals stay in the tree until their callers move, so
these cases are the Python side's own contract rather than a diff against them.
"""

import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO, cast

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus_windows import script_entries

"""Public API of this test module (empty)."""
__all__ = ()


class _Child:
    """A stand-in for ``subprocess.Popen`` that records what it was asked to run."""

    """The line the stand-in child writes to each stream it was given."""
    LINE = "child\n"

    def __init__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        returncode: int = 0,
    ) -> None:
        """Hold the recorded launch and the status ``wait`` reports."""
        self.argv = tuple(argv)
        self.env = dict(env) if env is not None else None
        for stream in (stdout, stderr):
            if stream is not None:
                stream.write(self.LINE)
                stream.flush()
        self.returncode = returncode
        self.waited = False
        # WHY: the Windows job-object enrolment reads Popen's process handle, and
        # this stand-in stands in for a real child.
        self._handle = -1

    def wait(self) -> int:
        """Record the wait and answer the fixed status."""
        self.waited = True
        return self.returncode


def _popen(
    children: list[_Child],
    *,
    returncode: int = 0,
    failure: OSError | None = None,
):
    """Return a ``Popen`` replacement that records each launch into ``children``."""

    def start(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
    ) -> _Child:
        """Record one launch, or raise the configured spawn failure."""
        if failure is not None:
            raise failure
        child = _Child(
            argv, env=env, stdout=stdout, stderr=stderr, returncode=returncode
        )
        children.append(child)
        return child

    return start


def _autoconfig_arguments() -> tuple[str, ...]:
    """Return the arguments the CamillaDSP task action passes."""
    return (
        "-CamillaDSPBin",
        "C:\\bin\\camilladsp.exe",
        "-Port",
        "1234",
        "-LogFile",
        "C:\\logs\\combined.log",
        "-StateFile",
        "C:\\state\\statefile.yml",
    )


def _secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``ProgramData`` at ``tmp_path`` and return the secrets directory."""
    monkeypatch.setenv("ProgramData", str(tmp_path))
    secrets_dir = tmp_path / "nucleus" / "secrets"
    secrets_dir.mkdir(parents=True)
    return secrets_dir


def test_autoconfig_starts_the_processor_without_a_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child gets the websocket server, the statefile, and no config."""
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.camilladsp_autoconfig_main(_autoconfig_arguments())
    assert status == 0
    assert children[0].argv == (
        "C:\\bin\\camilladsp.exe",
        "-p",
        "1234",
        "--statefile",
        "C:\\state\\statefile.yml",
        "-w",
        "--no_config",
        "-o",
        "C:\\logs\\combined.log",
    )
    assert children[0].waited


def test_autoconfig_creates_the_statefile_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The directory holding the statefile exists before the child needs it."""
    state_file = tmp_path / "state" / "statefile.yml"
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen([]))
    script_entries.camilladsp_autoconfig_main(
        (
            "-CamillaDSPBin",
            "camilladsp",
            "-Port",
            "1234",
            "-LogFile",
            str(tmp_path / "combined.log"),
            "-StateFile",
            str(state_file),
        )
    )
    assert state_file.parent.is_dir()


def test_autoconfig_answers_zero_when_the_processor_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The task records the supervisor's status, so a dead processor still exits 0."""
    children: list[_Child] = []
    monkeypatch.setattr(
        script_entries.subprocess, "Popen", _popen(children, returncode=9)
    )
    assert script_entries.camilladsp_autoconfig_main(_autoconfig_arguments()) == 0


def test_autoconfig_binds_positional_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bare value fills the first parameter still empty, as ``param()`` did."""
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.camilladsp_autoconfig_main(
        ("camilladsp", "1234", "combined.log", "statefile.yml")
    )
    assert status == 0
    assert children[0].argv[0] == "camilladsp"
    assert children[0].argv[2] == "1234"


def test_autoconfig_reports_missing_parameters(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A caller that omitted parameters gets the host's one line and status 1."""
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen([]))
    status = script_entries.camilladsp_autoconfig_main(("-CamillaDSPBin", "x"))
    captured = capsys.readouterr()
    assert status == 1
    assert "missing mandatory parameters: Port LogFile StateFile." in captured.err


def test_autoconfig_reports_an_unknown_parameter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A parameter no declaration carries is named, and nothing is started."""
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.camilladsp_autoconfig_main(
        (*_autoconfig_arguments(), "-Bogus", "x")
    )
    captured = capsys.readouterr()
    assert status == 1
    assert "matches parameter name 'Bogus'." in captured.err
    assert children == []


def test_autoconfig_reports_a_repeated_parameter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A parameter given twice is refused rather than silently overwritten."""
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen([]))
    status = script_entries.camilladsp_autoconfig_main(
        (*_autoconfig_arguments(), "-Port", "1235")
    )
    assert status == 1
    assert "'Port' is specified more than once." in capsys.readouterr().err


def test_autoconfig_reports_a_dangling_parameter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A parameter without a value is reported, and nothing is started."""
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen([]))
    status = script_entries.camilladsp_autoconfig_main(
        ("-CamillaDSPBin", "-Port", "1", "-LogFile", "l", "-StateFile", "s")
    )
    assert status == 1
    assert "Missing an argument for parameter" in capsys.readouterr().err


def test_autoconfig_answers_one_when_the_spawn_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unusable binary is the supervisor's own failure, which exits 1."""
    monkeypatch.setattr(
        script_entries.subprocess,
        "Popen",
        _popen([], failure=FileNotFoundError("camilladsp")),
    )
    assert script_entries.camilladsp_autoconfig_main(_autoconfig_arguments()) == 1


def test_heartbeat_appends_the_two_streams_to_two_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stdout and stderr reach their own files, and the earlier content stays."""
    stdout_log = tmp_path / "stdout.log"
    stderr_log = tmp_path / "stderr.log"
    stdout_log.write_text("earlier\n", encoding="utf-8")
    stderr_log.write_text("older\n", encoding="utf-8")
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.camilladsp_heartbeat_run_main(
        (
            "C:\\heartbeat.ps1",
            "1234",
            "C:\\config.yml",
            str(stdout_log),
            str(stderr_log),
        )
    )
    assert status == 0
    assert stdout_log.read_text(encoding="utf-8") == "earlier\nchild\n"
    assert stderr_log.read_text(encoding="utf-8") == "older\nchild\n"


def test_heartbeat_passes_the_port_and_config_through_the_handover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child is the handover naming the svc daemon, with both values quoted."""
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    script_entries.camilladsp_heartbeat_run_main(
        (
            str(tmp_path),
            "1234",
            "config.yml",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
        )
    )
    argv = children[0].argv
    assert argv[1:5] == ("-NoLogo", "-ExecutionPolicy", "Bypass", "-Command")
    command = argv[5]
    handover = tmp_path / "src" / "scripts" / "lib" / "python-handover.ps1"
    assert f". '{handover}'" in command
    assert (
        "Invoke-NucleusPythonHandover -Command 'svc' -Module 'nucleus_svc'" in command
    )
    assert f"-RepoRoot '{tmp_path}'" in command
    assert (
        "-Arguments @('daemon','camilladsp-heartbeat','--port','1234',"
        "'--config','config.yml')" in command
    )


def test_heartbeat_answers_zero_when_the_heartbeat_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The task records the wrapper's status, so a dead heartbeat still exits 0."""
    children: list[_Child] = []
    monkeypatch.setattr(
        script_entries.subprocess, "Popen", _popen(children, returncode=7)
    )
    status = script_entries.camilladsp_heartbeat_run_main(
        (
            "heartbeat.ps1",
            "1234",
            "config.yml",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
        )
    )
    assert status == 0


def test_heartbeat_reports_the_wrong_value_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller that passed the wrong number of values gets status 1 and a report."""
    status = script_entries.camilladsp_heartbeat_run_main(("heartbeat.ps1",))
    assert status == 1
    assert "camilladsp-heartbeat: expected 5 values" in capsys.readouterr().err


def test_litellm_publishes_the_key_files_and_the_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Present key files are trimmed into their variables beside the fixed settings."""
    secrets_dir = _secrets(tmp_path, monkeypatch)
    (secrets_dir / "openai.key").write_text("  sk-secret\n", encoding="utf-8")
    monkeypatch.delenv("REDIS_HOST", raising=False)
    monkeypatch.delenv("REDIS_PORT", raising=False)
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.litellm_run_main(
        (
            "litellm",
            "config.yml",
            "4000",
            "127.0.0.1",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
            '[{"file": "openai.key", "env": "OPENAI_API_KEY"}]',
            "127.0.0.1",
            "6379",
        ),
    )
    assert status == 0
    published = children[0].env
    assert published is not None
    assert published["OPENAI_API_KEY"] == "sk-secret"
    assert published["LITELLM_LOG"] == "WARNING"
    assert published["REDIS_HOST"] == "127.0.0.1"
    assert published["REDIS_PORT"] == "6379"


def test_litellm_skips_a_key_file_that_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key the catalog names but the host never provisioned publishes nothing."""
    _secrets(tmp_path, monkeypatch)
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.litellm_run_main(
        (
            "litellm",
            "config.yml",
            "4000",
            "127.0.0.1",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
            '[{"file": "absent.key", "env": "ABSENT_API_KEY"}]',
            "127.0.0.1",
            "6379",
        ),
    )
    assert status == 0
    published = children[0].env
    assert published is not None
    assert "ABSENT_API_KEY" not in published


def test_litellm_publishes_the_settings_before_the_key_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key file naming a setting wins, because the settings are published first."""
    secrets_dir = _secrets(tmp_path, monkeypatch)
    (secrets_dir / "redis.key").write_text("cache.internal\n", encoding="utf-8")
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    script_entries.litellm_run_main(
        (
            "litellm",
            "config.yml",
            "4000",
            "127.0.0.1",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
            '[{"file": "redis.key", "env": "REDIS_HOST"}]',
            "127.0.0.1",
            "6379",
        ),
    )
    published = children[0].env
    assert published is not None
    assert published["REDIS_HOST"] == "cache.internal"


def test_litellm_starts_the_gateway_with_the_given_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway gets the config link, the endpoint, and the drop-params flag."""
    _secrets(tmp_path, monkeypatch)
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    script_entries.litellm_run_main(
        (
            "C:\\bin\\litellm.exe",
            "C:\\config.yml",
            "4000",
            "0.0.0.0",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
            "[]",
            "127.0.0.1",
            "6379",
        ),
    )
    assert children[0].argv == (
        "C:\\bin\\litellm.exe",
        "--config",
        "C:\\config.yml",
        "--port",
        "4000",
        "--host",
        "0.0.0.0",
        "--drop_params",
    )


def test_litellm_answers_zero_when_the_gateway_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service records the wrapper's status, so a dead gateway still exits 0."""
    _secrets(tmp_path, monkeypatch)
    children: list[_Child] = []
    monkeypatch.setattr(
        script_entries.subprocess, "Popen", _popen(children, returncode=3)
    )
    status = script_entries.litellm_run_main(
        (
            "litellm",
            "config.yml",
            "4000",
            "127.0.0.1",
            str(tmp_path / "stdout.log"),
            str(tmp_path / "stderr.log"),
            "[]",
            "127.0.0.1",
            "6379",
        ),
    )
    assert status == 0


def test_litellm_reports_the_wrong_value_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A caller that passed the wrong number of values gets status 1 and a report."""
    status = script_entries.litellm_run_main(("litellm",))
    assert status == 1
    assert "litellm: expected 9 values" in capsys.readouterr().err


def test_replica_sync_prefers_the_installed_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A resolvable ``nucleus-cloud`` wins, and its status becomes the task's."""
    launched: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the launch and answer a fixed status."""
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=4, stdout="", stderr="")

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(
        script_entries.shutil, "which", lambda _name: "C:\\bin\\nucleus-cloud.exe"
    )
    status = script_entries.replica_sync_task_action_main(())
    assert status == 4
    assert launched == [("nucleus-cloud", "sync")]


def test_replica_sync_falls_back_to_the_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the command the ported module runs under this interpreter."""
    launched: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the launch and answer a fixed status."""
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(script_entries.shutil, "which", lambda _name: None)
    status = script_entries.replica_sync_task_action_main(())
    assert status == 0
    assert launched[-1] == (sys.executable, "-m", "nucleus_cloud", "sync")


def test_replica_sync_ignores_its_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    """The action takes no arguments, so any it is handed change nothing."""
    launched: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the launch and answer a fixed status."""
        launched.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(process, "run", run)
    monkeypatch.setattr(script_entries.shutil, "which", lambda _name: None)
    script_entries.replica_sync_task_action_main(("--unexpected", "value"))
    assert launched[-1][-1] == "sync"


def test_litellm_fails_when_the_secrets_directory_has_no_program_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``%ProgramData%`` the wrapper cannot name a key file and stops."""
    monkeypatch.delenv("ProgramData", raising=False)
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen([]))
    with pytest.raises(OSError, match="because it is null"):
        script_entries.litellm_run_main(
            (
                "litellm",
                "config.yml",
                "4000",
                "127.0.0.1",
                str(tmp_path / "stdout.log"),
                str(tmp_path / "stderr.log"),
                '[{"file": "openai.key", "env": "OPENAI_API_KEY"}]',
                "127.0.0.1",
                "6379",
            ),
        )


def test_the_job_enrolment_performs_nothing_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host without a job object must not reach for the Windows kernel API."""
    monkeypatch.setattr(script_entries.sys, "platform", "linux")
    child = _Child(("camilladsp",))
    script_entries._enrol_in_job(  # noqa: SLF001 - the seam under test
        cast("subprocess.Popen[bytes]", child)
    )
    assert not child.waited


def test_autoconfig_reports_a_port_that_is_not_a_number(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``[int] $Port`` refused a value it could not parse, and started nothing."""
    children: list[_Child] = []
    monkeypatch.setattr(script_entries.subprocess, "Popen", _popen(children))
    status = script_entries.camilladsp_autoconfig_main(
        ("camilladsp", "not-a-port", "combined.log", "statefile.yml")
    )
    assert status == 1
    assert 'Cannot convert value "not-a-port" to type "System.Int32".' in (
        capsys.readouterr().err
    )
    assert children == []


def test_main_runs_the_entry_point_the_command_word_names(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The handover names one command word, and it reaches that entry point."""
    status = script_entries.main(
        Invocation("camilladsp-heartbeat", ("only-one-value",), frozenset(), {})
    )
    assert status == 1
    assert "camilladsp-heartbeat: expected 5 values" in capsys.readouterr().err


def test_main_refuses_a_word_that_names_no_entry_point(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown word is reported rather than dispatched to a default."""
    status = script_entries.main(Invocation("camilladsp", (), frozenset(), {}))
    assert status == 2
    assert "unknown entry point: camilladsp" in capsys.readouterr().err


def test_the_handover_quotes_a_value_that_carries_a_quote(tmp_path: Path) -> None:
    """A checkout path with an apostrophe must not end the PowerShell string."""
    argument = script_entries.camilladsp_heartbeat_arguments(
        tmp_path / "o'brien",
        port=1234,
        config_file=tmp_path / "config.yml",
        stdout_log=tmp_path / "stdout.log",
        stderr_log=tmp_path / "stderr.log",
    )
    assert "-RepoRoot '" in argument
    assert "o''brien'" in argument

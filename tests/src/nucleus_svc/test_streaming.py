"""Streaming, hidden background children, and session prefix use for svc."""

import io
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TextIO, TypedDict, cast

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus_svc import (
    actions,
    camilladsp_heartbeat,
    cli,
    daemons,
    logview,
    ports,
    registry,
    supervisor,
)

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()

"""The unpatched runner used by spy helpers to launch real child processes."""
_REAL_RUN = stream.run


def _completed(
    argv: tuple[str, ...], code: int = 0, out: str = "", err: str = ""
) -> process.Completed:
    """Build a completed child result for a fake stream."""
    return process.Completed(argv=argv, returncode=code, stdout=out, stderr=err)


class _RunOptions(TypedDict, total=False):
    """The keyword values one stream.run call passes to the real runner."""

    display: stream.Display
    label: str
    reason: stream.HiddenReason | None
    cwd: Path | None
    env: Mapping[str, str] | None
    unset_env: Sequence[str]
    input: str | None
    timeout: float | None
    watch: stream.LockWatch | None
    check: bool
    stdio: stream.Stdio
    log: Path | None
    merge: bool
    out: TextIO | None
    err: TextIO | None
    stage: str
    report: stream.Report | None


def _typed(options: Mapping[str, object]) -> _RunOptions:
    """Narrow recorded stream.run keywords back to their declared signature."""
    # WHY the cast: the recorder receives exactly the keys stream.run declares,
    # while recording them as object erases each parameter's type.
    return cast("_RunOptions", options)


def _child(marker: str, gate: Path, exit_code: int = 0) -> tuple[str, ...]:
    """Build a child command that prints a marker and waits for a gate."""
    script = (
        "import pathlib, sys, time\n"
        f"print({marker!r}, flush=True)\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.01)\n"
        f"raise SystemExit({exit_code})\n"
    )
    return (sys.executable, "-u", "-c", script)


def _buffers(monkeypatch: pytest.MonkeyPatch) -> tuple[io.StringIO, io.StringIO]:
    """Replace the process streams with buffers the test can inspect."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stderr", err_buf)
    return out_buf, err_buf


def _spy(
    monkeypatch: pytest.MonkeyPatch,
    gate: Path,
    marker: str,
    exit_code: int = 0,
) -> tuple[list[tuple[tuple[str, ...], dict[str, object]]], list[process.Completed]]:
    """Replace the stream runner with a real gated child and record options."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []
    completed: list[process.Completed] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the original argv, then launch the marker child instead."""
        seen.append((tuple(argv), options))
        result = _REAL_RUN(_child(marker, gate, exit_code), **_typed(options))
        completed.append(result)
        return result

    monkeypatch.setattr(stream, "run", run)
    return seen, completed


def _run_gated(
    call: Callable[[], object],
    gate: Path,
    marker: str,
    out_buf: io.StringIO,
    err_buf: io.StringIO,
) -> object:
    """Run ``call`` while asserting the marker appears before the child exits."""
    outcome: list[object] = []
    errors_seen: list[BaseException] = []

    def target() -> None:
        """Invoke the command and retain its result or exception."""
        try:
            outcome.append(call())
        except BaseException as error:  # noqa: BLE001 -- re-raised after the join
            errors_seen.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    deadline = time.monotonic() + 5.0
    try:
        while marker not in out_buf.getvalue() + err_buf.getvalue():
            assert thread.is_alive(), "child exited before its marker was displayed"
            assert time.monotonic() < deadline, "marker was never displayed"
            time.sleep(0.01)
    finally:
        gate.write_text("go", encoding="utf-8")
    thread.join(timeout=5.0)
    assert not thread.is_alive(), "command blocked after releasing the child"
    assert not errors_seen, errors_seen
    return outcome[0]


def test_daemon_actions_stream_child_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Caddy streams its child output, and rclone tee-merges to its log."""
    out_buf, err_buf = _buffers(monkeypatch)
    monkeypatch.setattr(daemons.context, "user_root", lambda: tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", "before")
    monkeypatch.setenv("XDG_DATA_HOME", "before")
    monkeypatch.delenv("CADDYFILE_PATH", raising=False)
    gate = tmp_path / "caddy-gate"
    seen, completed = _spy(monkeypatch, gate, "caddy-marker", exit_code=0)
    assert (
        _run_gated(
            lambda: daemons.caddy(
                core_cli.parse(
                    cli.COMMAND_SPEC,
                    ("daemon", "caddy", "/etc/caddy/Caddyfile"),
                    allow_hidden=True,
                )
            ),
            gate,
            "caddy-marker",
            out_buf,
            err_buf,
        )
        == 0
    )
    argv, options = seen[0]
    assert argv == (
        "caddy",
        "run",
        "--config",
        "/etc/caddy/Caddyfile",
        "--adapter",
        "caddyfile",
    )
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == daemons._CADDY
    assert "caddy-marker" in out_buf.getvalue() + err_buf.getvalue()
    assert "caddy-marker" in completed[0].stdout

    log = tmp_path / "logs" / "rclone.log"
    log.parent.mkdir()
    gate2 = tmp_path / "rclone-gate"
    seen2, completed2 = _spy(monkeypatch, gate2, "rclone-marker", exit_code=3)
    assert (
        _run_gated(
            lambda: daemons._stream(("rclone", "mount", "remote:", "/mnt"), log),
            gate2,
            "rclone-marker",
            out_buf,
            err_buf,
        )
        == 3
    )
    assert seen2[0][0] == ("rclone", "mount", "remote:", "/mnt")
    assert seen2[0][1]["display"] is stream.Display.LIVE
    assert seen2[0][1]["label"] == daemons._RCLONE
    assert seen2[0][1]["merge"] is True
    assert seen2[0][1]["log"] == log
    assert "rclone-marker" in completed2[0].stdout
    assert "rclone-marker" in log.read_text(encoding="utf-8")
    assert "rclone-marker" in out_buf.getvalue() + err_buf.getvalue()


def test_daemon_background_child_is_hidden_with_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A heartbeat device probe stays hidden and reports its background reason."""
    marker = "hidden-background-marker"
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(command: list[str], **options: object) -> process.Completed:
        """Record the hidden options, then run a real marker child instead."""
        seen.append((tuple(command), options))
        child = (
            "import sys\n"
            "sys.stdout.reconfigure(newline='\\n')\n"
            f"print({marker!r}, flush=True)\n"
        )
        return _REAL_RUN(
            (sys.executable, "-u", "-c", child),
            **_typed(options),
        )

    monkeypatch.setattr(camilladsp_heartbeat.stream, "run", run)
    monkeypatch.setattr(
        camilladsp_heartbeat.shutil, "which", lambda name: f"/usr/bin/{name}"
    )
    assert camilladsp_heartbeat._run(["aplay", "-l"]) == marker + "\n"
    assert seen[0][0] == ("aplay", "-l")
    options = seen[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["label"] == "camilladsp-heartbeat"
    assert options["timeout"] == 10
    assert options["check"] is False
    captured = capsys.readouterr()
    assert marker not in captured.out + captured.err


def test_service_start_stop_forward_output_before_exit(
    monkeypatch: pytest.MonkeyPatch, macos: None, repo: Path, tmp_path: Path
) -> None:
    """A start and a stop show their child output while it is still running."""
    out_buf, err_buf = _buffers(monkeypatch)
    loaded = registry.Registry.load("MacBook", sudo_prefix=())
    entry = {
        "type": "macos-launchctl",
        "service": "local.demo",
        "scope": "user",
        "launchdDomain": "gui",
        "onDemand": True,
    }
    monkeypatch.setattr(actions, "_launchd_enabled", lambda *_a: True)
    monkeypatch.setattr(actions, "_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(actions.supervisor, "recover", lambda *_a: False)
    monkeypatch.setattr(actions.supervisor, "job_loaded", lambda *_a: True)
    start_seen: list[tuple[tuple[str, ...], dict[str, object]]] = []
    start_completed: list[process.Completed] = []
    start_gate = tmp_path / "start-gate"

    def start_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Let the enable call answer, and gate the start call on a real child."""
        key = tuple(argv)
        start_seen.append((key, options))
        if "start" in key:
            result = _REAL_RUN(_child("start-marker", start_gate), **_typed(options))
            start_completed.append(result)
            return result
        return _completed(key)

    monkeypatch.setattr(stream, "run", start_run)
    assert (
        _run_gated(
            lambda: actions.perform(
                loaded,
                "start",
                "demo",
                entry,
                None,
                sudo_prefix=(),
            ),
            start_gate,
            "start-marker",
            out_buf,
            err_buf,
        )
        is True
    )
    assert ("launchctl", "enable", "gui/501/local.demo") in [
        key for key, _options in start_seen
    ]
    start_options = next(options for key, options in start_seen if "start" in key)
    assert start_options["display"] is stream.Display.LIVE
    assert start_options["label"] == "svc"
    assert start_options["out"] is sys.stderr
    assert start_options["err"] is sys.stderr
    assert start_options["check"] is False
    assert "start-marker" in start_completed[0].stdout

    stop_gate = tmp_path / "stop-gate"
    stop_seen, stop_completed = _spy(monkeypatch, stop_gate, "stop-marker")
    assert (
        _run_gated(
            lambda: actions.perform(
                loaded,
                "stop",
                "demo",
                entry,
                None,
                sudo_prefix=(),
            ),
            stop_gate,
            "stop-marker",
            out_buf,
            err_buf,
        )
        is True
    )
    assert stop_seen[0][0] == ("launchctl", "kill", "SIGTERM", "gui/501/local.demo")
    assert stop_seen[0][1]["display"] is stream.Display.LIVE
    assert stop_seen[0][1]["label"] == "svc"
    assert "stop-marker" in err_buf.getvalue()
    assert "stop-marker" in stop_completed[0].stdout


def test_supervisor_read_probes_and_actions_use_session_prefix(
    runner: Runner, macos: None
) -> None:
    """System launchd reads and writes all carry the active session prefix."""
    entry = {
        "type": "macos-launchctl",
        "service": "local.demo",
        "scope": "system",
        "launchdDomain": "system",
    }
    runner.rule(
        ("sudo", "-n", "launchctl", "print", "system/local.demo"),
        out="state = running\n\tpid = 4242\n",
    )
    runner.rule(
        ("sudo", "-n", "launchctl", "list"),
        out="PID\tStatus\tLabel\n4242\t0\tlocal.demo\n",
    )
    runner.rule(
        ("sudo", "-n", "launchctl", "print-disabled", "system"),
        out='disabled services = {\n\t"local.demo" => enabled\n}\n',
    )
    runner.rule(
        ("sudo", "-n", "launchctl", "enable", "system/local.demo"),
        code=0,
    )
    prefix = ("sudo", "-n")
    status = supervisor.status("demo", entry, prefix)
    assert status["running"] is True
    assert status["pid"] == 4242
    assert status["enabled"] is True
    assert supervisor.diagnostic(entry, prefix) == "state=running"
    assert supervisor.job_loaded("system/local.demo", prefix) is True
    assert supervisor.service_enable("system/local.demo", prefix) == (True, "")
    assert runner.calls
    assert all(call[:2] == prefix for call in runner.calls)
    assert not runner.ran("launchctl")


def test_ports_and_logview_stream_waits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A port wait and a log tail stream live output under the svc label."""
    out_buf, err_buf = _buffers(monkeypatch)
    monkeypatch.setattr(ports.shutil, "which", lambda name: f"/usr/bin/{name}")
    port_seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_port_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the hidden port poll without printing its output."""
        port_seen.append((tuple(argv), dict(options)))
        return _completed(tuple(argv), out="LISTEN port-marker\n")

    monkeypatch.setattr(stream, "run", fake_port_run)
    assert ports.wait_for_port("9000", timeout=1.0) is True
    assert port_seen[0][0] == ("lsof", "-i", ":9000")
    assert port_seen[0][1]["display"] is stream.Display.HIDDEN
    assert port_seen[0][1]["reason"] is stream.HiddenReason.BACKGROUND
    assert port_seen[0][1]["label"] == "svc"
    assert "LISTEN port-marker" not in out_buf.getvalue() + err_buf.getvalue()
    monkeypatch.setattr(stream, "run", _REAL_RUN)

    log_file = tmp_path / "demo.log"
    log_file.write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(logview, "_log_files", lambda *_a: (str(log_file),))
    log_gate = tmp_path / "log-gate"
    log_seen, log_completed = _spy(monkeypatch, log_gate, "tail-marker")
    assert (
        _run_gated(
            lambda: logview._show_files({}, "demo", "10", False, ""),
            log_gate,
            "tail-marker",
            out_buf,
            err_buf,
        )
        is True
    )
    assert log_seen[0][0] == ("tail", "-n", "10", str(log_file))
    assert log_seen[0][1]["display"] is stream.Display.LIVE
    assert log_seen[0][1]["label"] == "svc"
    assert "tail-marker" in out_buf.getvalue()
    assert "tail-marker" in err_buf.getvalue()
    assert "tail-marker" in log_completed[0].stdout


def test_standalone_svc_interactive_prompts_once_and_shares_session(
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One interactive prompt starts a session whose prefix every call shares."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer sudo prompts and every privileged launchctl probe."""
        key = tuple(argv)
        calls.append((key, options))
        if key == ("sudo", "-v"):
            assert options["display"] is stream.Display.LIVE
            assert options["stdio"] is stream.Stdio.INHERIT
            assert options["reason"] is None
            return _completed(key)
        if key == ("sudo", "-n", "-v"):
            assert options["display"] is stream.Display.HIDDEN
            assert options["reason"] is stream.HiddenReason.BACKGROUND
            return _completed(key)
        if key[:2] == ("sudo", "-n"):
            rest = key[2:]
            if rest[:2] == ("launchctl", "print-disabled"):
                return _completed(
                    key,
                    out='disabled services = {\n\t"local.demo-daemon" => enabled\n}\n',
                )
            if rest[:2] == ("launchctl", "print"):
                return _completed(key, out="state = running\n\tpid = 4242\n")
            if rest[:2] == ("launchctl", "list"):
                return _completed(
                    key, out="PID\tStatus\tLabel\n4242\t0\tlocal.demo-daemon\n"
                )
            return _completed(key)
        return _completed(key, code=1)

    monkeypatch.setattr(stream, "run", run)
    assert cli.main(Invocation("svc", ("start", "demo-daemon"), frozenset(), {})) == 0
    keys = [key for key, _options in calls]
    assert keys.count(("sudo", "-v")) == 1
    assert keys.count(("sudo", "-n", "-v")) == 1
    assert all(key[0] == "sudo" for key in keys)
    assert all(key == ("sudo", "-v") or key[:2] == ("sudo", "-n") for key in keys)
    assert ("sudo", "-n", "launchctl", "enable", "system/local.demo-daemon") in keys
    assert ("sudo", "-n", "launchctl", "start", "local.demo-daemon") in keys
    assert ("sudo", "-n", "launchctl", "print", "system/local.demo-daemon") in keys
    assert capsys.readouterr().out == ""


def test_standalone_svc_noninteractive_never_prompts_and_fails_clearly(
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Strict env never prompts even when a terminal is available."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    monkeypatch.setenv("NUCLEUS_NONINTERACTIVE", "1")
    monkeypatch.setattr(cli.sudo, "controlling_terminal_available", lambda: True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail the hidden ticket check with a sudo message."""
        key = tuple(argv)
        calls.append((key, options))
        return _completed(key, code=1, err="a password is required\n")

    monkeypatch.setattr(stream, "run", run)
    assert cli.main(Invocation("svc", ("start", "demo-daemon"), frozenset(), {})) == 1
    assert [key for key, _options in calls] == [("sudo", "-n", "-v")]
    options = calls[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["label"] == "sudo"
    assert options["check"] is False
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "sudo -n -v failed with status 1" in captured.err
    assert "noninteractive mode requires a cached sudo ticket" in captured.err


def test_standalone_svc_interactive_auth_failure_reports_detail(
    monkeypatch: pytest.MonkeyPatch,
    macos: None,
    repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An interactive sudo -v exit 1 reports the command, status, and stderr."""
    monkeypatch.setattr(cli.sudo, "is_interactive", lambda: True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Fail the inherited sudo -v with a password error."""
        assert argv == ("sudo", "-v")
        assert options["stdio"] is stream.Stdio.INHERIT
        return _completed(argv, code=1, err="a password is required\n")

    monkeypatch.setattr(stream, "run", run)
    assert cli.main(Invocation("svc", ("start", "demo-daemon"), frozenset(), {})) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err
        == "svc: error: sudo -v failed with status 1: a password is required\n"
    )


def test_logview_presence_probe_is_hidden_with_background_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Listing services checks journal presence in a hidden labelled probe."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the hidden probe and report one journal entry exists."""
        seen.append((tuple(argv), options))
        return _completed(tuple(argv))

    monkeypatch.setattr(stream, "run", run)
    monkeypatch.setattr(logview.context, "host_name", lambda: "NixOS")
    monkeypatch.setattr(logview, "_log_files", lambda *_a: ())
    monkeypatch.setattr(logview, "_unit", lambda *_a: "demo.service")
    monkeypatch.setattr(logview.shutil, "which", lambda name: f"/usr/bin/{name}")
    row = registry.Row(
        key="demo",
        display="Demo",
        entry={"scope": "user"},
        instance="demo",
        row_class="live",
        firing_kind="daemon",
    )
    assert logview.has_logs({}, row, sudo_prefix=()) is True
    assert seen[0][0] == (
        "journalctl",
        "-u",
        "demo.service",
        "-n",
        "1",
        "--quiet",
        "--no-pager",
    )
    options = seen[0][1]
    assert options["display"] is stream.Display.HIDDEN
    assert options["reason"] is stream.HiddenReason.BACKGROUND
    assert options["label"] == "svc"
    assert options["check"] is False
    seen.clear()
    system_row = registry.Row(
        key="demo",
        display="Demo",
        entry={"scope": "system"},
        instance="demo",
        row_class="live",
        firing_kind="daemon",
    )
    assert logview.has_logs({}, system_row, sudo_prefix=("sudo", "-n")) is True
    assert seen[0][0] == (
        "sudo",
        "-n",
        "journalctl",
        "-u",
        "demo.service",
        "-n",
        "1",
        "--quiet",
        "--no-pager",
    )

"""Live child visibility and hidden secret handling for the Windows host package."""

import io
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import pytest

from nucleus.core import process, stream
from nucleus_windows import (
    hermes_config,
    pwsh_module_removal,
    safe_delete_shims,
    scheduled_tasks,
    service_entries,
    setup_cargo_binstall,
    system_keys,
    tooling,
)
from nucleus_windows.editors import vscode_config

"""Public API of this test module (empty)."""
__all__ = ()

"""The unpatched runner used by spies to launch real child processes."""
_REAL_RUN = stream.run


@dataclass(frozen=True, slots=True)
class _Seen:
    """The recorded arguments and options of one stream-runner call."""

    argv: tuple[str, ...]
    display: stream.Display
    label: str
    reason: stream.HiddenReason | None
    cwd: Path | None
    env: dict[str, str] | None
    unset_env: tuple[str, ...]
    input: str | None
    timeout: float | None
    check: bool
    stdio: stream.Stdio
    log: Path | None
    merge: bool
    out: TextIO | None
    err: TextIO | None


def _completed(
    argv: tuple[str, ...], *, returncode: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Build a completed child result."""
    return process.Completed(
        argv=argv, returncode=returncode, stdout=stdout, stderr=stderr
    )


def _child(
    gate: Path,
    ready: Path,
    *,
    out_lines: Sequence[str] = (),
    err_lines: Sequence[str] = (),
    env_names: Sequence[str] = (),
) -> tuple[str, ...]:
    """Build a child command that writes a ready file, prints lines, and waits."""
    code = [
        "import os, pathlib, sys, time",
        "sys.stdout.reconfigure(newline='\\n')",
        "sys.stderr.reconfigure(newline='\\n')",
        f"pathlib.Path({str(ready)!r}).write_text('ready', encoding='utf-8')",
    ]
    code.extend(f"print({line!r}, flush=True)" for line in out_lines)
    code.extend(
        f"print({name!r} + '=' + os.environ.get({name!r}, 'absent'), flush=True)"
        for name in env_names
    )
    code.extend(f"sys.stderr.write({(line + chr(10))!r})" for line in err_lines)
    if err_lines:
        code.append("sys.stderr.flush()")
    code.extend(
        (
            f"while not pathlib.Path({str(gate)!r}).exists():",
            "    time.sleep(0.01)",
        )
    )
    return (sys.executable, "-u", "-c", "\n".join(code))


def _buffers(monkeypatch: pytest.MonkeyPatch) -> tuple[io.StringIO, io.StringIO]:
    """Replace this process's streams with buffers the test can inspect."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stderr", err_buf)
    return out_buf, err_buf


def _spy(
    monkeypatch: pytest.MonkeyPatch,
    gate: Path,
    ready: Path,
    *,
    out_lines: Sequence[str],
    err_lines: Sequence[str] = (),
    env_names: Sequence[str] = (),
) -> tuple[list[_Seen], list[process.Completed]]:
    """Replace the stream runner with a real gated child and record its options."""
    seen: list[_Seen] = []
    completed: list[process.Completed] = []

    def run(
        argv: Sequence[str],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None = None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        unset_env: Sequence[str] = (),
        input: str | None = None,
        timeout: float | None = None,
        check: bool = False,
        stdio: stream.Stdio = stream.Stdio.PIPE,
        log: Path | None = None,
        merge: bool = False,
        out: TextIO | None = None,
        err: TextIO | None = None,
        report: stream.Report | None = None,
        stage: str = "rebuild",
    ) -> process.Completed:
        """Record one call, then stream the gated child under the same options."""
        record = _Seen(
            argv=tuple(argv),
            display=display,
            label=label,
            reason=reason,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            unset_env=tuple(unset_env),
            input=input,
            timeout=timeout,
            check=check,
            stdio=stdio,
            log=log,
            merge=merge,
            out=out,
            err=err,
        )
        seen.append(record)
        result = _REAL_RUN(
            _child(
                gate,
                ready,
                out_lines=out_lines,
                err_lines=err_lines,
                env_names=env_names,
            ),
            display=record.display,
            label=record.label,
            reason=record.reason,
            cwd=record.cwd,
            env=record.env,
            unset_env=record.unset_env,
            input=record.input,
            timeout=record.timeout,
            check=record.check,
            stdio=record.stdio,
            log=record.log,
            merge=record.merge,
            out=record.out,
            err=record.err,
            report=report,
            stage=stage,
        )
        completed.append(result)
        return result

    monkeypatch.setattr(stream, "run", run)
    return seen, completed


def _run_gated[T](
    call: Callable[[], T],
    gate: Path,
    marker: str,
    out_buf: io.StringIO,
    err_buf: io.StringIO,
) -> T:
    """Run ``call`` while asserting the marker appears before the child exits."""
    outcome: list[T] = []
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


def test_windows_setup_commands_stream_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A setup probe is announced and its parsed output is labeled on stderr."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "crate-gate"
    ready = tmp_path / "crate.ready"
    marker = "setup-marker"
    seen, completed = _spy(
        monkeypatch,
        gate,
        ready,
        out_lines=(marker, "demo v1.2.3:"),
    )
    installed = _run_gated(
        setup_cargo_binstall._installed_crates, gate, marker, out_buf, err_buf
    )
    assert seen[0].argv == (setup_cargo_binstall._CARGO, "install", "--list")
    assert seen[0].display is stream.Display.LIVE
    assert seen[0].label == setup_cargo_binstall._COMMAND
    assert seen[0].check is False
    assert seen[0].out is sys.stderr
    assert seen[0].err is sys.stderr
    assert completed[0].stdout.startswith(marker)
    assert installed == (("demo", "1.2.3"),)
    assert out_buf.getvalue() == ""
    assert f"{setup_cargo_binstall._COMMAND}: {marker}\n" in err_buf.getvalue()


def test_windows_scheduled_tasks_and_service_entries_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task Scheduler statements and task entry commands stream live with labels."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "task-gate"
    ready = tmp_path / "task.ready"
    marker = "task-marker"
    seen, _completed = _spy(monkeypatch, gate, ready, out_lines=(marker,))
    _run_gated(
        lambda: scheduled_tasks.run("Get-ScheduledTask"),
        gate,
        marker,
        out_buf,
        err_buf,
    )
    assert seen[0].argv == scheduled_tasks._command("Get-ScheduledTask")
    assert seen[0].display is stream.Display.LIVE
    assert seen[0].label == scheduled_tasks._LABEL
    assert seen[0].out is sys.stderr
    assert seen[0].err is sys.stderr
    assert out_buf.getvalue() == ""
    assert f"{scheduled_tasks._LABEL}: {marker}\n" in err_buf.getvalue()

    out_buf.truncate(0)
    out_buf.seek(0)
    gate2 = tmp_path / "entry-gate"
    ready2 = tmp_path / "entry.ready"
    marker2 = "entry-marker"
    seen2, _completed2 = _spy(monkeypatch, gate2, ready2, out_lines=(marker2,))
    ok = _run_gated(
        lambda: service_entries._prek_run("prek", ("run",), tmp_path).ok,
        gate2,
        marker2,
        out_buf,
        err_buf,
    )
    assert ok is True
    assert seen2[0].argv == ("prek", "run")
    assert seen2[0].label == "prek"
    assert seen2[0].cwd == tmp_path
    assert f"prek: {marker2}\n" in out_buf.getvalue()


def test_windows_secret_decrypt_is_hidden_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A decryption child stays hidden, keeps raw stdout, and leaks nothing."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "secret-gate"
    ready = tmp_path / "secret.ready"
    marker = "secret-plaintext-marker"
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", "secret-age-key-path")
    monkeypatch.setenv("SOPS_AGE_SSH_PRIVATE_KEY_FILE", "secret-age-ssh-path")
    seen, completed = _spy(
        monkeypatch,
        gate,
        ready,
        out_lines=(marker,),
        err_lines=(marker,),
        env_names=("SOPS_AGE_KEY_FILE", "SOPS_AGE_SSH_PRIVATE_KEY_FILE"),
    )
    outcome: list[process.Completed] = []
    errors_seen: list[BaseException] = []

    def target() -> None:
        """Run the decryption child and retain its result or exception."""
        try:
            outcome.append(
                service_entries._runner(("sops", "--decrypt"), {"PATH": "/bin"})
            )
        except BaseException as error:  # noqa: BLE001 -- re-raised after the join
            errors_seen.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    deadline = time.monotonic() + 5.0
    try:
        while not ready.exists():
            assert thread.is_alive(), "child exited before it became ready"
            assert time.monotonic() < deadline, "child never became ready"
            time.sleep(0.01)
        assert thread.is_alive()
        assert out_buf.getvalue() == ""
        assert err_buf.getvalue() == ""
    finally:
        gate.write_text("go", encoding="utf-8")
    thread.join(timeout=5.0)
    assert not thread.is_alive(), "command blocked after releasing the child"
    assert not errors_seen, errors_seen
    assert seen[0].display is stream.Display.HIDDEN
    assert seen[0].reason is stream.HiddenReason.SECRET
    assert seen[0].label == service_entries._COMMAND
    assert seen[0].env is not None
    assert "SOPS_AGE_KEY_FILE" not in seen[0].env
    assert "SOPS_AGE_SSH_PRIVATE_KEY_FILE" not in seen[0].env
    assert "SOPS_AGE_KEY_FILE" in seen[0].unset_env
    assert "SOPS_AGE_SSH_PRIVATE_KEY_FILE" in seen[0].unset_env
    assert outcome[0].stdout == (
        marker + "\nSOPS_AGE_KEY_FILE=absent\nSOPS_AGE_SSH_PRIVATE_KEY_FILE=absent\n"
    )
    assert outcome[0].stderr == marker + "\n"
    assert "secret-age-key-path" not in out_buf.getvalue() + err_buf.getvalue()
    assert "secret-age-ssh-path" not in out_buf.getvalue() + err_buf.getvalue()
    assert completed == outcome
    assert marker not in out_buf.getvalue() + err_buf.getvalue()
    assert marker not in caplog.text


def test_windows_editors_and_config_commands_announce_and_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Editor probes and config commands announce their child and stream labels."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "editor-gate"
    ready = tmp_path / "editor.ready"
    marker = "editor-marker"
    seen, completed = _spy(monkeypatch, gate, ready, out_lines=(marker, "0x1"))
    enabled = _run_gated(vscode_config._developer_mode, gate, marker, out_buf, err_buf)
    assert enabled is True
    assert seen[0].argv[:3] == (
        process.executable("reg"),
        "query",
        vscode_config._APP_MODEL_UNLOCK,
    )
    assert seen[0].display is stream.Display.LIVE
    assert seen[0].label == vscode_config._COMMAND
    assert seen[0].out is sys.stderr
    assert completed[0].stdout.startswith(marker)
    assert f"{vscode_config._COMMAND}: {marker}\n" in err_buf.getvalue()

    gate2 = tmp_path / "config-gate"
    ready2 = tmp_path / "config.ready"
    marker2 = "config-marker"
    seen2, completed2 = _spy(monkeypatch, gate2, ready2, out_lines=(marker2,))
    result = _run_gated(
        lambda: hermes_config._run(("hermes", "--version")),
        gate2,
        marker2,
        out_buf,
        err_buf,
    )
    assert result.ok is True
    assert seen2[0].argv == ("hermes", "--version")
    assert seen2[0].label == hermes_config._LABEL
    assert seen2[0].display is stream.Display.LIVE
    assert completed2[0].stdout == marker2 + "\n"
    assert f"{hermes_config._LABEL}: {marker2}\n" in out_buf.getvalue()


def test_windows_system_and_tooling_probes_stream_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """System and tooling probes stream live while keeping parsed stdout raw."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "probe-gate"
    ready = tmp_path / "probe.ready"
    marker = "probe-marker"
    seen, completed = _spy(monkeypatch, gate, ready, out_lines=(marker, "found"))
    available = _run_gated(
        lambda: tooling._module_available("demo"), gate, marker, out_buf, err_buf
    )
    assert available is True
    assert seen[0].argv[:2] == (process.executable("pwsh"), "-NoProfile")
    assert seen[0].label == "tooling"
    assert seen[0].display is stream.Display.LIVE
    assert seen[0].out is sys.stderr
    assert completed[0].stdout == marker + "\nfound\n"
    assert f"tooling: {marker}\n" in err_buf.getvalue()

    gate2 = tmp_path / "service-gate"
    ready2 = tmp_path / "service.ready"
    marker2 = "service-marker"
    seen2, completed2 = _spy(monkeypatch, gate2, ready2, out_lines=(marker2, "RUNNING"))
    running = _run_gated(
        lambda: system_keys._service_running("demo"), gate2, marker2, out_buf, err_buf
    )
    assert running is True
    assert seen2[0].argv == ("sc.exe", "query", "demo")
    assert seen2[0].label == system_keys._COMMAND
    assert seen2[0].display is stream.Display.LIVE
    assert completed2[0].stdout == marker2 + "\nRUNNING\n"
    assert f"{system_keys._COMMAND}: {marker2}\n" in err_buf.getvalue()


def test_windows_cleanup_and_shim_commands_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup and shim registration commands stream live under stable labels."""
    out_buf, err_buf = _buffers(monkeypatch)
    gate = tmp_path / "shim-gate"
    ready = tmp_path / "shim.ready"
    marker = "shim-marker"
    seen, completed = _spy(monkeypatch, gate, ready, out_lines=(marker,))
    _run_gated(
        lambda: safe_delete_shims._append_autorun("cmd /c echo", "marker"),
        gate,
        marker,
        out_buf,
        err_buf,
    )
    assert seen[0].argv[:2] == (process.executable("powershell"), "-NoProfile")
    assert seen[0].label == safe_delete_shims._LABEL
    assert seen[0].display is stream.Display.LIVE
    assert completed[0].stdout == marker + "\n"
    assert f"{safe_delete_shims._LABEL}: {marker}\n" in out_buf.getvalue()

    gate2 = tmp_path / "cleanup-gate"
    ready2 = tmp_path / "cleanup.ready"
    marker2 = "cleanup-marker"
    seen2, completed2 = _spy(monkeypatch, gate2, ready2, out_lines=(marker2,))
    cleaned = _run_gated(
        lambda: pwsh_module_removal._powershell("Get-Module"),
        gate2,
        marker2,
        out_buf,
        err_buf,
    )
    assert seen2[0].argv[:2] == (process.executable("pwsh"), "-NoProfile")
    assert seen2[0].label == pwsh_module_removal._COMMAND
    assert seen2[0].display is stream.Display.LIVE
    assert cleaned.stdout == marker2 + "\n"
    assert completed2[0].stdout == marker2 + "\n"
    assert f"{pwsh_module_removal._COMMAND}: {marker2}\n" in err_buf.getvalue()

"""``cloud status``, ``cloud restart``, and the mount-table reading behind them."""

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
from nucleus_cloud import cli, status, usage

from .conftest import _REAL_RUN, Runner, set_registry

"""Public API of this test module (empty)."""
__all__ = ()

"""The Windows process scan the module runs, so a test can match its argv."""
_WINDOWS_SCAN = status._WINDOWS_SCAN


def _windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the Windows limb of the process plumbing on any test machine.

    Only ``sys.platform`` moves: the ``host`` fixture still names the registry
    entry, so the fixtures need no Windows host key.
    """
    monkeypatch.setattr(sys, "platform", "win32")


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("cloud", arguments, frozenset(), {}))


def _mounts(*entries: dict[str, object]) -> dict[str, object]:
    """Return a registry document whose only mounts are ``entries``."""
    return {
        "primaryUser": "tester",
        "tester": {"cloudDrives": {"mounts": list(entries), "replicas": []}},
    }


def test_status_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The subcommand parser shows the shared usage text and stops."""
    assert _run("status", "--help") == 0
    assert capsys.readouterr().out.startswith("usage: nucleus cloud ")


def test_status_rejects_an_unknown_argument(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """``--jsonn`` is a caller mistake, not a mount name."""
    assert _run("status", "--jsonn") == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "cloud: error: unsupported argument '--jsonn'\n" + usage.TEXT
    )
    assert captured.out == ""


def test_status_reports_an_empty_json_array_for_no_enabled_mount(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A disabled mount is not declared for the runtime side either."""
    set_registry(
        repo,
        _mounts(
            {
                "id": "Off",
                "localPath": "clouds/Off",
                "enable": False,
                "remoteName": "Off",
            }
        ),
    )
    assert _run("status", "--json") == 0
    assert capsys.readouterr().out == "[]\n"


def test_status_reports_no_declared_mounts_in_text(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """The text surface says whose registry was empty."""
    set_registry(repo, _mounts())
    assert _run("status") == 0
    assert capsys.readouterr().out == (
        "cloud: no enabled cloud mounts are declared for user 'tester'\n"
    )


def test_status_reports_up_down_and_the_unknown_state(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """The mount table decides up and down, and an unreadable one stays apart."""
    set_registry(
        repo,
        _mounts(
            {"id": "Up", "localPath": "clouds/Up", "remoteName": "Up"},
            {"id": "Down", "localPath": "clouds/Down", "remoteName": "Down"},
        ),
    )
    runner.rule(("mount",), out=f"{home}/clouds/Up on {home}/clouds/Up (fuse)\n")
    assert _run("status") == 0
    captured = capsys.readouterr()
    assert f"cloud: Up up {home}/clouds/Up\n" in captured.out
    assert f"cloud: Down down {home}/clouds/Down\n" in captured.out
    assert "cloud: --- Up log (last 20 lines) ---\n" in captured.out
    log = home / "logs" / "cloud-drive-mount-Up" / "mount.log"
    assert f"cloud: (no log yet at {log})\n" in captured.out


def test_status_warns_when_the_mount_table_cannot_be_read(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """``mount`` exiting non-zero is the ``unknown:`` state, not ``down``."""
    set_registry(repo, _mounts({"id": "Up", "localPath": "clouds/Up"}))
    runner.rule(("mount",), code=1)
    assert _run("status") == 0
    captured = capsys.readouterr()
    assert (
        f"cloud: warning: Up state unknown (mount-status-1) at {home}/clouds/Up\n"
        in captured.err
    )


def test_status_warns_about_a_mount_without_a_local_path(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A mount that resolves to no mount point is named and skipped."""
    set_registry(repo, _mounts({"id": "Empty", "localPath": "", "remoteName": "x"}))
    assert _run("status") == 0
    captured = capsys.readouterr()
    assert (
        "cloud: warning: cloud mount 'Empty' declares no local path; it is skipped\n"
        in captured.err
    )
    assert "cloud: no enabled cloud mounts" in captured.out


def test_status_prints_the_last_twenty_log_lines(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
) -> None:
    """The tail is 20 lines, and the mount id heads the block."""
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("mount",), out=f"iCloud: on {home}/clouds/iCloud (fuse)\n")
    log = home / "logs" / "cloud-drive-mount-iCloud" / "mount.log"
    log.parent.mkdir(parents=True)
    log.write_text("".join(f"line{n}\n" for n in range(25)), encoding="utf-8")
    assert _run("status") == 0
    captured = capsys.readouterr()
    assert "line5\n" in captured.out
    assert "line4\n" not in captured.out
    assert captured.out.endswith("line24\n")


def test_status_json_carries_the_documented_field_order(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """``status --json`` is one compact array whose keys keep the documented order."""
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("mount",), out=f"iCloud: on {home}/clouds/iCloud (fuse)\n")
    log = home / "logs" / "cloud-drive-mount-iCloud" / "mount.log"
    log.parent.mkdir(parents=True)
    log.write_text("one\ntwo\n", encoding="utf-8")
    assert _run("status", "--json") == 0
    document = [
        {
            "id": "iCloud",
            "mount_point": f"{home}/clouds/iCloud",
            "log_file": str(log),
            "state": "up",
            "up": True,
            "log_tail": ["one", "two"],
        }
    ]
    # WHY json.dumps: the document quotes paths, and a Windows path carries
    # backslashes the JSON text must escape.
    expected = json.dumps(document, separators=(",", ":")) + "\n"
    assert capsys.readouterr().out == expected


def test_status_json_keeps_the_unknown_state(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """An unreadable table leaves ``up`` false and keeps the reason in ``state``."""
    set_registry(repo, _mounts({"id": "Up", "localPath": "clouds/Up"}))
    runner.rule(("mount",), code=2)
    assert _run("status", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document[0]["state"] == "unknown:mount-status-2"
    assert document[0]["up"] is False


def test_status_does_not_read_a_path_mention_as_a_mount(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """Only ``on <path> (`` counts; a source that merely names the path does not."""
    set_registry(repo, _mounts({"id": "Up", "localPath": "clouds/Up"}))
    runner.rule(("mount",), out=f"rclone {home}/clouds/Up on /dev/null (fuse)\n")
    assert _run("status", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document[0]["state"] == "down"
    assert document[0]["up"] is False


def test_status_reports_an_empty_mount_table(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
    posix_platform: None,
) -> None:
    """An empty table reads as down, not as unknown."""
    set_registry(repo, _mounts({"id": "Up", "localPath": "clouds/Up"}))
    runner.rule(("mount",), out="")
    assert _run("status", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document[0]["state"] == "down"


def test_status_reports_a_missing_services_registry(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """A checkout without ``services.json`` cannot name the cloud-drive entry."""
    path = repo / "src" / "nucleus_svc" / "services.json"
    path.unlink()
    assert _run("status") == 1
    assert (
        f"cloud: error: services registry not found at {path}\n"
        in capsys.readouterr().err
    )


def test_status_reports_a_missing_host_entry(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """The cloud-drive service must carry the host this command runs on."""
    path = repo / "src" / "nucleus_svc" / "services.json"
    path.write_text(
        json.dumps({"cloud-drive": {"hosts": {"NixOS": {}}}}), encoding="utf-8"
    )
    assert _run("status") == 1
    assert (
        "cloud: error: no cloud-drive service entry for host 'MacBook' in "
        f"{path}\n" in capsys.readouterr().err
    )


def test_restart_terminates_every_matching_rclone(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """The mount point is the match key, so an unrelated rclone is left alone."""
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(
        ("ps", "-eo", "pid=,args="),
        out=(
            f"  4242 rclone mount iCloud: {home}/clouds/iCloud --vfs-cache-mode off\n"
            f"  4343 rclone mount Other: {home}/clouds/Other\n"
            "  4444 launchctl print local.cloud-mount.iCloud\n"
        ),
    )
    assert _run("restart") == 0
    captured = capsys.readouterr()
    assert (
        "cloud: iCloud rclone stopped; the platform manager remounts it within 30s\n"
        in captured.out
    )
    assert runner.ran("kill", "-TERM", "4242")
    assert not runner.ran("kill", "-TERM", "4343")
    assert not runner.ran("kill", "-TERM", "4444")


def test_restart_reports_a_mount_without_a_process(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """No matching process is not an error; the manager starts it on its beat."""
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("ps", "-eo", "pid=,args="), out="  1 /sbin/launchd\n")
    assert _run("restart") == 0
    assert capsys.readouterr().out == (
        "cloud: iCloud has no running rclone; the platform manager starts it on "
        "its next beat\n"
    )
    assert not runner.ran("kill")


def test_restart_skips_a_failed_process_scan(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    posix_platform: None,
) -> None:
    """A ``ps`` that cannot be read is reported instead of read as no process."""
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("ps", "-eo", "pid=,args="), code=1)
    assert _run("restart") == 0
    assert (
        "cloud: warning: iCloud could not scan processes for the mount point; "
        "restart skipped\n" in capsys.readouterr().err
    )


def test_restart_finds_and_stops_rclone_through_cim_on_windows(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    home: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows has no ``ps``: CIM lists the process and ``Stop-Process`` ends it."""
    _windows(monkeypatch)
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(
        ("pwsh.exe", "-NoProfile", "-Command"),
        out=(
            f"4242 rclone mount iCloud: {home}/clouds/iCloud --vfs-cache-mode off\n"
            f"4343 rclone mount Other: {home}/clouds/Other\n"
        ),
    )
    assert _run("restart") == 0
    assert (
        "cloud: iCloud rclone stopped; the platform manager remounts it within 30s\n"
        in capsys.readouterr().out
    )
    scan = _WINDOWS_SCAN
    assert "Get-CimInstance" in scan and "rclone.exe" in scan
    assert runner.argv("pwsh.exe", "-NoProfile", "-Command", scan)
    assert runner.ran("pwsh.exe", "-NoProfile", "-Command", "Stop-Process -Id 4242")
    assert not runner.ran("pwsh.exe", "-NoProfile", "-Command", "Stop-Process -Id 4343")
    assert not runner.ran("ps")
    assert not runner.ran("kill")


def test_restart_reports_a_failed_cim_scan_on_windows(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreadable CIM query keeps the warning instead of reading as no process."""
    _windows(monkeypatch)
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("pwsh.exe",), code=1)
    assert _run("restart") == 0
    assert (
        "cloud: warning: iCloud could not scan processes for the mount point; "
        "restart skipped\n" in capsys.readouterr().err
    )
    assert not runner.ran("pwsh.exe", "-NoProfile", "-Command", "Stop-Process")


def test_restart_reports_a_mount_without_a_process_on_windows(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing to restart is a zero exit, not an error, on either host."""
    _windows(monkeypatch)
    set_registry(repo, _mounts({"id": "iCloud", "localPath": "clouds/iCloud"}))
    runner.rule(("pwsh.exe", "-NoProfile", "-Command", _WINDOWS_SCAN), out="")
    assert _run("restart") == 0
    assert capsys.readouterr().out == (
        "cloud: iCloud has no running rclone; the platform manager starts it on "
        "its next beat\n"
    )
    assert not runner.ran("pwsh.exe", "-NoProfile", "-Command", "Stop-Process")


def test_restart_ignores_extra_arguments(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """``restart`` takes no arguments, so a stray token is inert."""
    set_registry(repo, _mounts())
    assert _run("restart", "--nope") == 0
    assert "cloud: no enabled cloud mounts" in capsys.readouterr().out


def test_the_module_exposes_both_actions() -> None:
    """The two mount-table actions live together because they share the targets."""
    assert callable(status.run)
    assert callable(status.restart)


def test_cloud_status_probes_stream_live(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The status process probe announces and streams its output live."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("status-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("123 rclone mount remote: /clouds/iCloud", flush=True)\n'
        'print("status-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = _REAL_RUN

    def fake_run(command, **options):
        """Record the status options and run a real child process."""
        observed.append((tuple(command), dict(options)))
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            shown_argv=tuple(command),
            check=False,
            out=options.get("out"),
            err=options.get("err"),
        )

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(status.stream, "run", fake_run)
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    results: list[object] = []
    errors: list[BaseException] = []

    def scan() -> None:
        """Run the real process probe and record its result or error."""
        try:
            results.append(status._scan())
        except BaseException as error:  # noqa: BLE001 -- asserted below
            errors.append(error)

    thread = threading.Thread(target=scan)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "status-marker" in error:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "status-marker" in error
        assert "cloud: running ps -eo pid=,args=" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert errors == []
    assert len(results) == 1
    result = results[0]
    assert isinstance(result, process.Completed)
    assert result.ok
    assert "123 rclone mount remote: /clouds/iCloud" in result.stdout
    assert observed
    assert observed[0][0] == ("ps", "-eo", "pid=,args=")
    assert observed[0][1]["display"] is stream.Display.LIVE
    assert observed[0][1]["label"] == "cloud"
    assert "cloud: status-marker" in error
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error

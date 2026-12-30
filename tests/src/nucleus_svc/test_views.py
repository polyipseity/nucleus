"""Log surface tests: ``logs``, ``log-paths``, and ``log-config``."""

import json
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import logs_settings
from nucleus_svc import cli, logview

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("svc", arguments, frozenset(), {}))


def _write_log(home: Path, text: str) -> Path:
    """Write one demo-agent log file under the temporary log root."""
    directory = home / "logs" / "demo-agent"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "stdout.log"
    path.write_text(text, encoding="utf-8")
    return path


def test_logs_without_a_name_lists_available_services(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The listing names each row and marks the ones with nothing to read."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    assert _run("logs") == 0
    out = capsys.readouterr().out
    assert out.startswith("Available services:\n\n")
    assert "  demo-agent                     capture=all      (no logs yet)" in out


def test_logs_without_a_name_lists_ids_as_json(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--json`` turns the listing into one compact array of ids."""
    runner.rule(("launchctl", "list"), out="PID\tStatus\tLabel\n")
    assert _run("logs", "--json") == 0
    assert json.loads(capsys.readouterr().out) == [
        "demo-agent",
        "demo-daemon",
        "local.cloud-mount.iCloud",
    ]


def test_logs_prints_the_tail_of_every_file(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One file's tail reaches stdout through the sanitizer."""
    path = _write_log(home, "old\nnew\n")
    runner.rule(("tail", "-n", "10", str(path)), out="old\nnew\n")
    assert _run("logs", "demo-agent") == 0
    assert capsys.readouterr().out == "old\nnew\n"


def test_logs_passes_the_line_count_and_raw_switch(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``-n`` reaches ``tail`` and ``--raw`` skips the sanitizer."""
    path = _write_log(home, "")
    runner.rule(("tail", "-n", "3", str(path)), out="\x1b[31mred\x1b[0m\r\n")
    assert _run("logs", "-n", "3", "--raw", "demo-agent") == 0
    assert capsys.readouterr().out == "\x1b[31mred\x1b[0m\r\n"


def test_logs_sanitizes_terminal_escapes_by_default(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The default output carries no escape sequence and no carriage return."""
    path = _write_log(home, "")
    runner.rule(("tail", "-n", "10", str(path)), out="\x1b[31mred\x1b[0m\r\n")
    assert _run("logs", "demo-agent") == 0
    assert capsys.readouterr().out == "red\n"


def test_logs_warns_when_a_service_has_not_written_yet(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty log store is a warning, not a failure."""
    assert _run("logs", "demo-agent") == 0
    assert capsys.readouterr().err == "svc: warning: demo-agent — no log files found\n"


def test_logs_refuses_an_unknown_option_and_name(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both mistakes name what the parser refused."""
    assert _run("logs", "--bogus") == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("svc: error: unknown option '--bogus'\n")
    assert "usage: nucleus svc logs" in captured.err
    assert _run("logs", "nope") == 1
    assert (
        capsys.readouterr().err
        == "svc: error: logs: nope — service not found in registry\n"
    )


def test_logs_reads_the_journal_on_nixos(
    nixos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A systemd unit is read through journalctl, with ``--since`` when asked."""
    runner.rule(
        (
            "journalctl",
            "-u",
            "demo-agent.service",
            "-n",
            "5",
            "--no-pager",
            "-o",
            "cat",
            "--since",
            "2026-01-01",
        ),
        out="line\n",
    )
    assert _run("logs", "-n", "5", "--since", "2026-01-01", "demo-agent") == 0
    assert capsys.readouterr().out == "line\n"


@pytest.mark.parametrize(
    ("name", "unit", "prefix"),
    (
        ("demo-agent", "demo-agent.service", ()),
        ("demo-daemon", "demo-daemon.service", ("sudo", "-n")),
    ),
)
def test_logs_threads_session_prefix_only_for_system_journal(
    nixos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    unit: str,
    prefix: tuple[str, ...],
) -> None:
    """System-scope journal reads carry the svc session prefix; user reads stay bare."""
    monkeypatch.setattr(cli, "_needs_session", lambda *_args, **_kwargs: True)
    expected = (
        *prefix,
        "journalctl",
        "-u",
        unit,
        "-n",
        "10",
        "--no-pager",
        "-o",
        "cat",
    )
    runner.rule(expected, out="journal-line\n")
    assert _run("logs", name) == 0
    assert capsys.readouterr().out == "journal-line\n"
    assert expected in runner.calls
    opposite = (
        ("journalctl", "-u", unit, "-n", "10", "--no-pager", "-o", "cat")
        if prefix
        else (
            "sudo",
            "-n",
            "journalctl",
            "-u",
            unit,
            "-n",
            "10",
            "--no-pager",
            "-o",
            "cat",
        )
    )
    assert opposite not in runner.calls


def test_log_paths_prints_each_file(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``log-paths`` prints paths and never reads them."""
    path = _write_log(home, "x\n")
    assert _run("log-paths", "demo-agent") == 0
    assert capsys.readouterr().out == f"{path}\n"


def test_log_config_prints_the_merged_block(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The text form shows only the fields that carry a value."""
    assert _run("log-config", "demo-agent") == 0
    assert capsys.readouterr().out == (
        "demo-agent:\n"
        "  capture: all\n"
        "  maxSize: 10000000\n"
        "  maxFiles: 4\n"
        "  compress: true\n"
        "  sanitize: true\n"
    )


def test_log_config_takes_its_size_fallback_from_the_rotation_constant(
    macos: None,
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A service with no size of its own shows the one rotation fallback, wherever it moves."""
    monkeypatch.setattr(logs_settings, "ROTATION_MAX_SIZE", 4096)
    assert _run("log-config", "demo-agent") == 0
    assert "  maxSize: 4096\n" in capsys.readouterr().out


def test_log_config_json_keeps_nulls(
    macos: None, repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON form carries every key, including the unset ones."""
    assert _run("log-config", "--json", "demo-agent") == 0
    assert json.loads(capsys.readouterr().out) == {
        "version": 1,
        "demo-agent": {
            "capture": "all",
            "maxSize": 10000000,
            "maxFiles": 4,
            "compress": True,
            "sanitize": True,
            "level": None,
            "eventLog": None,
        },
    }


def test_log_config_deduplicates_instances_of_one_key(
    macos: None,
    repo: Path,
    home: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two instances of one registry entry print one block."""
    runner.rule(
        ("launchctl", "list"),
        out="PID\tStatus\tLabel\n4242\t0\tlocal.cloud-mount.iCloud\n",
    )
    assert _run("log-config", "cloud-drive", "local.cloud-mount.iCloud") == 0
    assert capsys.readouterr().out.count("cloud-drive:\n") == 1


def test_sanitizer_removes_osc_and_control_characters() -> None:
    """The sanitizer keeps text and drops the terminal control it carries."""
    text = "a\x1b]0;title\x07b\x00c\r\n"
    assert logview.sanitize(text) == "abc\n"

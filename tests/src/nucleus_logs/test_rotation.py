"""Tests for rotation, archive expiry, and the ``gc`` combination."""

import os
import sys
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
from nucleus_logs import cli, console, context, rotation
from tests.src.nucleus_logs.stub import Recorder

"""Public API of this test module (empty)."""
__all__ = ()

"""A modification time far enough in the past to be expired by any retention."""
_OLD = 1_600_000_000

"""The day length the expiry cutoff counts in."""
_DAY = 86400


def _invoke(args: list[str]) -> int:
    """Run ``nucleus logs`` with ``args`` after the command name."""
    return cli.main(Invocation("logs", tuple(args), frozenset(), {}))


def _missing_error(path: Path) -> str:
    """Return the message ``stat`` raises for the absent ``path`` on this host.

    WHY the host's own text: POSIX renders this failure as ``[Errno 2] No such
    file or directory`` and Windows as ``[WinError 2] The system cannot find the
    file specified``, so the expected line comes from the same call rather than
    from one host's spelling.
    """
    try:
        path.stat()
    except OSError as error:
        return str(error)
    raise AssertionError(f"'{path}' exists")


"""One recorded gzip call: argv, report, and stage."""
_GzipCall = tuple[tuple[str, ...], stream.Report | None, str]


@pytest.fixture
def gzip_calls(monkeypatch: pytest.MonkeyPatch) -> list[_GzipCall]:
    """Record every gzip child and its report/stage, and compress its archive."""
    recorded: list[_GzipCall] = []

    def run(
        argv: tuple[str, ...],
        *,
        display: stream.Display,
        label: str,
        check: bool,
        report: stream.Report | None,
        stage: str,
    ) -> process.Completed:
        """Stand in for the real child, renaming as ``gzip -f`` would."""
        assert display == stream.Display.LIVE
        assert label == "logs"
        assert check is False
        recorded.append((tuple(argv), report, stage))
        archive = Path(argv[-1])
        archive.replace(Path(f"{archive}.gz"))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(rotation.stream, "run", run)
    return recorded


def _write(directory: Path, name: str, size: int) -> Path:
    """Write ``size`` bytes to one log file and return its path."""
    path = directory / name
    path.write_bytes(b"x" * size)
    return path


def test_rotate_archives_compresses_and_truncates(
    logs_dir: Path, gzip_calls: list[_GzipCall]
) -> None:
    """A live log over the limit becomes one compressed archive, and is emptied."""
    live = _write(logs_dir, "app.log", 2048)
    assert (
        _invoke(
            ["rotate", "--max-size", "1024", "--max-files", "4", "--compress", "true"]
        )
        == 0
    )
    assert gzip_calls == [
        (("gzip", "-f", str(logs_dir / "app.1.log")), None, "post-apply")
    ]
    assert (logs_dir / "app.1.log.gz").is_file()
    assert live.read_bytes() == b""


def test_rotate_without_compression_keeps_a_plain_archive(
    logs_dir: Path, gzip_calls: list[_GzipCall]
) -> None:
    """``--compress false`` leaves the archive readable without a gzip child."""
    _write(logs_dir, "app.log", 2048)
    assert _invoke(["rotate", "--max-size", "1024", "--compress", "false"]) == 0
    assert (logs_dir / "app.1.log").read_bytes() == b"x" * 2048
    assert gzip_calls == []


def test_rotate_keeps_the_archive_window(
    logs_dir: Path, removal: Recorder, gzip_calls: list[_GzipCall]
) -> None:
    """The oldest archive is dropped and the rest renumber before the copy."""
    _write(logs_dir, "app.log", 2048)
    (logs_dir / "app.1.log").write_text("one", encoding="utf-8")
    (logs_dir / "app.2.log").write_text("two", encoding="utf-8")
    (logs_dir / "app.4.log").write_text("oldest", encoding="utf-8")
    assert (
        _invoke(
            ["rotate", "--max-size", "1024", "--max-files", "4", "--compress", "false"]
        )
        == 0
    )
    assert removal.paths == [logs_dir / "app.4.log"]
    assert removal.arguments == [(None, "post-apply")]
    assert (logs_dir / "app.3.log").read_text(encoding="utf-8") == "two"
    assert (logs_dir / "app.2.log").read_text(encoding="utf-8") == "one"
    assert (logs_dir / "app.1.log").read_bytes() == b"x" * 2048


def test_rotate_dry_run_reports_the_settings(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """``--dry-run`` names the root, the threshold, the window, and compression."""
    live = _write(logs_dir, "app.log", 2048)
    assert (
        _invoke(
            [
                "rotate",
                "--max-size",
                "1024",
                "--max-files",
                "2",
                "--compress",
                "true",
                "--dry-run",
            ]
        )
        == 0
    )
    assert capsys.readouterr().out == (
        f"logs: [dry-run] would rotate logs in '{logs_dir}' larger than 1024 bytes "
        "(keeping 2 archives, compress=true)\n"
    )
    assert live.read_bytes() == b"x" * 2048


def test_rotate_reads_the_schema_defaults(
    repo: Path, logs_dir: Path, gzip_calls: list[_GzipCall]
) -> None:
    """With no flags, the threshold and compression come from the logging schema."""
    _write(logs_dir, "app.log", 2048)
    assert _invoke(["rotate"]) == 0
    assert gzip_calls == [
        (("gzip", "-f", str(logs_dir / "app.1.log")), None, "post-apply")
    ]


def test_rotate_falls_back_with_a_warning(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """An unresolvable checkout warns and keeps the built-in defaults."""

    def fail() -> Path:
        """Stand in for a checkout the command cannot resolve."""
        raise console.LogsError("no checkout")

    monkeypatch.setattr(context, "repository_root", fail)
    assert _invoke(["rotate", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.err.startswith(
        "logs: warning: repo root unresolvable; using the built-in maxSize default"
    )
    assert "larger than 10000000 bytes (keeping 4 archives, compress=true)" in (
        captured.out
    )


def test_rotate_honours_the_scope_flag(
    system_logs: Path, gzip_calls: list[_GzipCall]
) -> None:
    """``--scope system`` rotates the SYSTEM root."""
    _write(system_logs, "svc.log", 2048)
    assert (
        _invoke(
            ["rotate", "--max-size", "1024", "--compress", "false", "--scope", "system"]
        )
        == 0
    )
    assert (system_logs / "svc.1.log").is_file()


def test_expire_removes_only_archives_past_the_window(
    logs_dir: Path, removal: Recorder
) -> None:
    """Old archives go, fresh archives and live logs stay."""
    old_gz = logs_dir / "app.1.log.gz"
    old_plain = logs_dir / "app.3.log"
    fresh = logs_dir / "app.2.log.gz"
    live = logs_dir / "app.log"
    for path in (old_gz, old_plain, fresh, live):
        path.write_text("{}\n", encoding="utf-8")
    for path in (old_gz, old_plain, live):
        os.utime(path, (_OLD, _OLD))
    assert _invoke(["expire", "--expiry", "7d"]) == 0
    assert removal.paths == [old_gz, old_plain]
    assert removal.arguments == [(None, "post-apply"), (None, "post-apply")]
    assert fresh.exists()
    assert live.exists()


def test_expire_dry_run_changes_nothing(
    capsys: pytest.CaptureFixture[str], logs_dir: Path, removal: Recorder
) -> None:
    """``--dry-run`` reports the window without deleting anything."""
    old = logs_dir / "app.1.log.gz"
    old.write_text("{}\n", encoding="utf-8")
    os.utime(old, (_OLD, _OLD))
    assert _invoke(["expire", "--expiry", "7d", "--dry-run"]) == 0
    assert capsys.readouterr().out == (
        f"logs: [dry-run] would expire archives older than 7d in '{logs_dir}'\n"
    )
    assert removal.paths == []


def test_expire_reads_the_environment_expiry(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """``NUCLEUS_LOG_EXPIRY`` is the default window, and the flag still wins."""
    monkeypatch.setenv("NUCLEUS_LOG_EXPIRY", "1d")
    assert _invoke(["expire", "--dry-run"]) == 0
    assert "older than 1d in" in capsys.readouterr().out
    assert _invoke(["expire", "--dry-run", "--expiry", "30d"]) == 0
    assert "older than 30d in" in capsys.readouterr().out


def test_expire_ignores_the_gc_retention(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    logs_dir: Path,
) -> None:
    """Log retention defaults to 7d and never follows ``NUCLEUS_GC_EXPIRY``.

    A resolver reading both would pass the default and the decoupling case while
    silently preferring the GC variable, so precedence is asserted explicitly:
    the two were one variable once, and raising GC retention raised log
    retention with it.
    """
    assert _invoke(["expire", "--dry-run"]) == 0
    assert "older than 7d in" in capsys.readouterr().out
    monkeypatch.setenv("NUCLEUS_GC_EXPIRY", "99d")
    assert _invoke(["expire", "--dry-run"]) == 0
    assert "older than 7d in" in capsys.readouterr().out
    monkeypatch.setenv("NUCLEUS_LOG_EXPIRY", "30d")
    assert _invoke(["expire", "--dry-run"]) == 0
    assert "older than 30d in" in capsys.readouterr().out


def test_expire_honours_the_scope_flag(system_logs: Path, removal: Recorder) -> None:
    """``--scope system`` expires the SYSTEM root."""
    old = system_logs / "svc.1.log.gz"
    old.write_text("{}\n", encoding="utf-8")
    os.utime(old, (_OLD, _OLD))
    assert _invoke(["expire", "--scope", "system"]) == 0
    assert removal.paths == [old]


def test_gc_rotates_then_expires(
    logs_dir: Path, removal: Recorder, gzip_calls: list[_GzipCall]
) -> None:
    """``gc`` rotates first and then expires."""
    live = _write(logs_dir, "app.log", 2048)
    old = logs_dir / "app.9.log"
    old.write_text("{}\n", encoding="utf-8")
    os.utime(old, (_OLD, _OLD))
    assert (
        _invoke(
            [
                "gc",
                "--max-size",
                "1024",
                "--max-files",
                "4",
                "--compress",
                "true",
                "--expiry",
                "7d",
            ]
        )
        == 0
    )
    assert live.read_bytes() == b""
    assert (logs_dir / "app.1.log.gz").is_file()
    assert removal.paths == [old]


@pytest.mark.parametrize(
    ("expiry", "days"),
    (
        ("7d", 7),
        ("0d", 0),
        ("24h", 1),
        ("30h", 2),
        ("7", 7),
        ("abc", 7),
        ("abcd", 0),
        ("-3d", -3),
    ),
)
def test_expiry_days_resolves_to_whole_days(expiry: str, days: int) -> None:
    """Day and hour durations resolve to whole days."""
    assert rotation.expiry_days(expiry) == days


def test_expire_skips_a_nonpositive_window(logs_dir: Path, removal: Recorder) -> None:
    """A zero-day window deletes nothing."""
    old = logs_dir / "app.1.log.gz"
    old.write_text("{}\n", encoding="utf-8")
    os.utime(old, (_OLD, _OLD))
    assert _invoke(["expire", "--expiry", "0d"]) == 0
    assert removal.paths == []


def test_expire_keeps_an_archive_inside_the_window(
    logs_dir: Path, removal: Recorder
) -> None:
    """An archive younger than the whole-day cutoff stays."""
    archive = logs_dir / "app.1.log"
    archive.write_text("{}\n", encoding="utf-8")
    os.utime(archive, (time.time() - 2 * _DAY, time.time() - 2 * _DAY))
    assert _invoke(["expire", "--expiry", "7d"]) == 0
    assert removal.paths == []


@pytest.mark.parametrize(
    ("flag", "args"),
    (
        ("--max-size", ["rotate", "--max-size", "abc"]),
        ("--max-size", ["rotate", "--max-size", "abc", "--dry-run"]),
        ("--max-files", ["gc", "--max-files", "abc"]),
        ("--max-files", ["gc", "--max-files", "abc", "--dry-run"]),
    ),
)
def test_a_count_flag_fails_in_both_forms(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    logs_dir: Path,
    flag: str,
    args: list[str],
) -> None:
    """``--dry-run`` cannot accept a value the real run refuses.

    The checkout is pinned so the only line stderr carries is the usage error; an
    unresolvable one warns about each default it fell back to first.
    """
    assert _invoke(args) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"logs: error: {flag} takes an integer, not 'abc'\n"


def test_rotate_reports_a_path_that_vanishes(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    logs_dir: Path,
) -> None:
    """A log that disappears between the walk and the stat is one error line.

    With the checkout pinned, the defaults come from the schema and the walk is
    the only thing that fails, so stderr holds that one line and nothing else.
    """
    vanished = logs_dir / "app.log"
    monkeypatch.setattr(
        rotation, "_rotation_candidates", lambda _directory: iter((vanished,))
    )
    assert _invoke(["rotate", "--max-size", "1024"]) == 1
    assert capsys.readouterr().err == (
        f"logs: error: failed to inspect '{vanished}': {_missing_error(vanished)}\n"
    )


def test_expire_reports_a_path_that_vanishes(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    logs_dir: Path,
) -> None:
    """An archive that disappears between the walk and the stat is one error line."""
    vanished = logs_dir / "app.1.log.gz"
    monkeypatch.setattr(
        rotation, "_expiry_candidates", lambda _directory: iter((vanished,))
    )
    assert _invoke(["expire", "--expiry", "7d"]) == 1
    assert capsys.readouterr().err == (
        f"logs: error: failed to inspect '{vanished}': {_missing_error(vanished)}\n"
    )


def test_rotate_writes_through_a_symlinked_log_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A symlinked log root keeps the archive, the live file, and its truncation."""
    physical = tmp_path / "physical"
    physical.mkdir()
    link = tmp_path / "logs"
    link.symlink_to(physical)
    live = _write(link, "deployed.log", 2048)
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(link))
    assert (
        _invoke(
            ["rotate", "--max-size", "1024", "--max-files", "4", "--compress", "false"]
        )
        == 0
    )
    assert (physical / "deployed.1.log").read_bytes() == b"x" * 2048
    assert (link / "deployed.1.log").is_file()
    assert live.is_file()
    assert live.read_bytes() == b""


def test_log_rotation_announces_work(
    capsys: pytest.CaptureFixture[str], logs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rotating gzip child announces its label and streams live."""
    live = _write(logs_dir, "app.log", 2048)
    real_run = rotation.stream.run
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(
        argv: tuple[str, ...],
        *,
        display: stream.Display,
        label: str,
        check: bool,
        **options: object,
    ) -> process.Completed:
        """Record the gzip argv and run a portable stand-in with its options."""
        del options
        calls.append(
            (tuple(argv), {"display": display, "label": label, "check": check})
        )
        code = (
            "import os, sys; src = sys.argv[1]; "
            "os.replace(src, src + '.gz'); "
            "sys.stdout.write('gzip-progress\\n'); "
            "sys.stderr.write('gzip-note\\n')"
        )
        return real_run(
            (sys.executable, "-c", code, str(argv[-1])),
            display=display,
            label=label,
            check=check,
        )

    monkeypatch.setattr(rotation.stream, "run", run)

    rotation.rotate_file(live, max_size=1024, max_files=4, compress=True)

    assert calls == [
        (
            ("gzip", "-f", str(logs_dir / "app.1.log")),
            {
                "display": rotation.stream.Display.LIVE,
                "label": "logs",
                "check": False,
            },
        )
    ]
    captured = capsys.readouterr()
    assert "logs: running " in captured.err
    assert "logs: gzip-progress" in captured.out
    assert "logs: gzip-note" in captured.err
    assert (logs_dir / "app.1.log.gz").is_file()

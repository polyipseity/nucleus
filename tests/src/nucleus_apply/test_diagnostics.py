"""Behaviour of the apply-failure evidence collector.

What the suite pins is the contract after a failed apply: the derivation is
discovered from the failure the operator actually hit rather than a literal,
every section is written even when a probe fails, and the collector changes
nothing.
"""

import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus.core.cli import Parsed
from nucleus_apply import cli, diagnostics

"""Public API of this test module (empty)."""
__all__: tuple[str, ...] = ()

"""The synthetic derivation a failure message names."""
_FAILING = (
    "/nix/store/zzzz1111222233334444555566667777-darwin-system-99.01.synthetic.drv"
)

"""A second, different synthetic derivation, to prove discovery is not a literal."""
_SECOND = "/nix/store/qqqq1212121212121212121212121212-nixos-system-98.02.synthetic.drv"

"""The synthetic deriver the eval-cache database records."""
_CURRENT = (
    "/nix/store/yyyy8888999900001111222233334444-nixos-system-99.01.synthetic.drv"
)


def _message(directory: Path, deriver: str, name: str = "failure.txt") -> Path:
    """Write a captured failure message naming ``deriver``."""
    path = directory / name
    path.write_text(f"synthetic apply error references {deriver}\n")
    return path


def _answers(
    monkeypatch: pytest.MonkeyPatch,
    *,
    nix_ok: bool = True,
    version: str = "nix-version-stub=2.99",
) -> list[tuple[str, ...]]:
    """Stand in for every child the collector runs and record its argv."""
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Answer one probe the way the real program would."""
        recorded = tuple(argv)
        calls.append(recorded)
        if not nix_ok and recorded[:1] == ("nix",):
            return process.Completed(
                argv=recorded,
                returncode=1,
                stdout="",
                stderr=f"stub: {recorded[1]} probe failed",
            )
        match recorded[0]:
            case "nix" if recorded[1] == "--version":
                return process.Completed(
                    argv=recorded, returncode=0, stdout=version + "\n", stderr=""
                )
            case "nix":
                return process.Completed(
                    argv=recorded,
                    returncode=0,
                    stdout=f"config-args={' '.join(recorded[3:])}\n",
                    stderr="",
                )
            case "nix-store":
                return process.Completed(
                    argv=recorded,
                    returncode=0,
                    stdout=f"nix-store-query={' '.join(recorded[1:])}\n",
                    stderr="",
                )
            case "ps":
                return process.Completed(
                    argv=recorded,
                    returncode=0,
                    stdout="gc-stub-process pid=4242 command=nix-collect-garbage\n",
                    stderr="",
                )
            case _:
                return process.Completed(
                    argv=recorded, returncode=64, stdout="", stderr="unexpected child"
                )

    monkeypatch.setattr(diagnostics.stream, "run", run)
    return calls


def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deriver: str) -> Path:
    """Point the home directory at ``tmp_path`` and seed one eval-cache database.

    WHY both home variables: the cache lives under ``Path.home()``, which POSIX
    expands from ``HOME`` and ``ntpath`` from ``USERPROFILE``.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    database = tmp_path / ".cache" / "nix" / "eval-cache-v6" / "fixture.sqlite"
    database.parent.mkdir(parents=True)
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE Attributes (drvPath TEXT)")
    connection.execute("INSERT INTO Attributes VALUES (?)", (deriver,))
    connection.commit()
    connection.close()
    (tmp_path / ".cache" / "nix" / "eval-cache-marker").write_text("")
    return database


def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the collector at a fixture configuration file instead of ``/etc/nix``."""
    conf = tmp_path / "nix.conf"
    conf.write_text("experimental-features = nix-command flakes\n")
    monkeypatch.setattr(
        diagnostics, "_CONFIG_FILES", (str(conf), str(tmp_path / "absent"))
    )
    return conf


def _report(tmp_path: Path) -> str:
    """Return the second argument the collector wrote."""
    return (tmp_path / "report.txt").read_text()


def test_the_report_holds_every_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every section is present, and each names what it found."""
    calls = _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    diagnostics.collect(tmp_path / "report.txt", _message(tmp_path, _FAILING))
    report = _report(tmp_path)
    for header in (
        "=== nix version ===",
        "=== nix config ===",
        "=== effective config files ===",
        "=== failing derivation ===",
        "=== current generation deriver ===",
        "=== eval cache listing ===",
        "=== gc processes ===",
    ):
        assert header in report
    assert "nix-version-stub=2.99" in report
    assert "config-args=eval-cache keep-derivations keep-outputs min-free max-free" in (
        report
    )
    assert "experimental-features = nix-command flakes" in report
    assert "--- " + str(tmp_path / "absent") + " ---\nabsent" in report
    assert ("nix", "--version") in calls
    assert "gc-stub-process pid=4242 command=nix-collect-garbage" in report


def test_the_failing_derivation_comes_from_the_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A different captured message yields a different derivation and query."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    diagnostics.collect(
        tmp_path / "second.txt", _message(tmp_path, _SECOND, "second-message.txt")
    )
    report = (tmp_path / "second.txt").read_text()
    assert _SECOND in report
    assert _FAILING not in report
    assert f"nix-store-query=-q --hash {_SECOND}" in report


def test_the_current_deriver_comes_from_the_eval_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cached deriver is read from the database and then queried."""
    _answers(monkeypatch)
    database = _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    diagnostics.collect(tmp_path / "report.txt", None)
    report = _report(tmp_path)
    assert "source=eval-cache-db" in report
    assert f"db={database}" in report
    assert _CURRENT in report
    assert f"nix-store-query=-q --hash {_CURRENT}" in report
    assert "eval-cache-marker" in report


def test_a_derivation_that_is_gone_is_reported_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A collected derivation that no longer exists says so instead of vanishing."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    diagnostics.collect(tmp_path / "report.txt", _message(tmp_path, _FAILING))
    report = _report(tmp_path)
    assert f"path={_FAILING}\nabsent" in report


def test_a_failing_nix_probe_is_recorded_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both nix probes can fail and the rest of the evidence is still written."""
    _answers(monkeypatch, nix_ok=False)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    diagnostics.collect(tmp_path / "report.txt", None)
    report = _report(tmp_path)
    assert "nix version query failed" in report
    assert "nix config query failed" in report
    assert "no failure message supplied; failing derivation not discovered" in report
    assert "=== gc processes ===" in report
    assert "gc-stub-process pid=4242" in report


def test_a_missing_failure_message_file_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A message path that does not exist is named rather than silently skipped."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    absent = tmp_path / "missing.txt"
    diagnostics.collect(tmp_path / "report.txt", absent)
    assert f"failure message file not found: {absent}" in _report(tmp_path)


def test_a_message_without_a_derivation_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A captured message naming no derivation says so."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    message = tmp_path / "failure.txt"
    message.write_text("error: cannot build the requested system\n")
    diagnostics.collect(tmp_path / "report.txt", message)
    assert "no derivation path in failure message" in _report(tmp_path)


def test_a_database_that_cannot_be_read_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A corrupt eval-cache database is named, and the next one is still tried."""
    _answers(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    broken = tmp_path / ".cache" / "nix" / "eval-cache-v6" / "broken.sqlite"
    broken.parent.mkdir(parents=True)
    broken.write_text("not a database\n")
    _config(tmp_path, monkeypatch)
    diagnostics.collect(tmp_path / "report.txt", None)
    report = _report(tmp_path)
    assert f"eval-cache query failed for {broken}" in report
    assert "no eval-cache DB deriver found" in report


def test_the_collector_writes_nothing_to_stdout_and_deletes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The report is the only output, and every input survives."""
    _answers(monkeypatch)
    database = _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    message = _message(tmp_path, _FAILING)
    before = sorted(str(path) for path in tmp_path.rglob("*"))
    diagnostics.collect(tmp_path / "report.txt", message)
    after = sorted(str(path) for path in tmp_path.rglob("*"))
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert set(before) <= set(after)
    assert database.exists() and message.exists()


def test_output_probe_streams_live_to_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Diagnostics probes stream live under their label without touching stdout."""
    calls: list[dict[str, object]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the probe options and answer a version string."""
        del argv
        calls.append(options)
        return process.Completed(argv=(), returncode=0, stdout="nix 2.99\n", stderr="")

    monkeypatch.setattr(diagnostics.stream, "run", fake)
    assert diagnostics._output(("nix", "--version")) == ("nix 2.99", True)
    assert calls[0]["display"] is stream.Display.LIVE
    assert calls[0]["label"] == "diagnostics"
    assert calls[0]["check"] is False
    assert calls[0]["out"] is sys.stderr
    assert calls[0]["err"] is sys.stderr


def _parsed(*arguments: str) -> Parsed:
    """Parse one diagnostics route through the production ``nucleus apply`` grammar."""
    return core_cli.parse(cli.COMMAND_SPEC, ("diagnostics", *arguments))


def test_run_requires_an_output_path(capsys: pytest.CaptureFixture[str]) -> None:
    """A missing report path is a shared usage mistake that exits with status 2."""
    assert cli.main(Invocation("apply", ("diagnostics",), frozenset(), {})) == 2
    error = capsys.readouterr().err
    assert "missing required argument 'output-file'" in error
    assert "usage: nucleus apply diagnostics [options] <output-file>" in error


def test_run_writes_the_report_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two positional arguments become the report and the captured message."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    message = _message(tmp_path, _SECOND)
    assert diagnostics.run(_parsed(str(tmp_path / "report.txt"), str(message))) == 0
    assert _SECOND in _report(tmp_path)


def test_run_reports_an_unwritable_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A report that cannot be written is one error line, not a traceback."""
    _answers(monkeypatch)
    _cache(tmp_path, monkeypatch, _CURRENT)
    _config(tmp_path, monkeypatch)
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the directory belongs\n")
    with pytest.raises(Exception) as raised:
        diagnostics.run(_parsed(str(blocked / "report.txt")))
    assert "cannot write" in str(raised.value)
    assert "cannot write" in capsys.readouterr().err


def test_diagnostics_forwards_report_and_stage_to_stream_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every evidence probe runs through the supplied report and stage."""
    calls: list[dict[str, object]] = []

    def fake(argv: Sequence[str], **options: object) -> process.Completed:
        """Record each probe's options and answer success."""
        del argv
        calls.append(options)
        return process.Completed(argv=(), returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(stream, "run", fake)
    report = stream.Report(frozenset({"diagnostics"}), tmp_path / "apply.log")
    diagnostics.collect(
        tmp_path / "report.txt",
        None,
        report=report,
        stage="diagnostics",
    )
    assert calls
    assert all(options["report"] is report for options in calls)
    assert all(options["stage"] == "diagnostics" for options in calls)

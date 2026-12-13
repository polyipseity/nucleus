"""Tests for step 05: discovery order, the tally contract, and the failure report."""

import time
from dataclasses import replace
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus.core.process import Completed
from nucleus_test.checks import script_and_framework_tests
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""The tally line a clean enrolled suite prints."""
_TALLY = "checking\n# nucleus-tally passes=1 failed=0\n"

"""A suite that enrols in the tally contract and reports a clean run."""
_PASSING = """\
#!/usr/bin/env bash
. "{lib}/test-lib.sh"
echo "checking"
echo "# nucleus-tally passes=1 failed=0"
"""

"""A suite that enrols but never prints a tally, so it crashed on the way."""
_SILENT = """\
#!/usr/bin/env bash
. "{lib}/test-lib.sh"
echo "checking"
"""

"""A suite that prints no tally and never sources the library, so it is exempt."""
_EXEMPT = """\
#!/usr/bin/env bash
echo "no tally here"
"""

"""A suite that only the step's deadline ends."""
_HANGING = """\
#!/usr/bin/env bash
sleep 30
"""


def _context(root: Path) -> RunContext:
    """Return the run's context for ``root``."""
    wave = root / ".wave"
    wave.mkdir(exist_ok=True)
    return RunContext(
        number=5,
        repo_root=root,
        wave=wave,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )


def _git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the git queries discovery makes, ignoring nothing."""

    def fake_run(argv: tuple[str, ...], **_options: object) -> Completed:
        """Report a work tree and ignore no path."""
        if "rev-parse" in argv:
            return Completed(argv=argv, returncode=0, stdout="true\n", stderr="")
        return Completed(argv=argv, returncode=1, stdout="", stderr="")

    monkeypatch.setattr(process, "run", fake_run)


def _suite(root: Path, name: str, text: str) -> Path:
    """Write one suite under ``tests/scripts`` and return its path."""
    path = root / "tests" / "scripts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    library = root / "tests" / "scripts" / "test-lib.sh"
    library.write_text("", encoding="utf-8")
    path.write_text(text.format(lib=str(path.parent)), encoding="utf-8")
    return path


def test_discovery_runs_the_framework_suites_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A framework break explains the rest, so those suites lead in a fixed order."""
    _git(monkeypatch)
    _suite(tmp_path, "zeta-tests.sh", _EXEMPT)
    _suite(tmp_path, "alpha-tests.sh", _EXEMPT)
    _suite(tmp_path, "test-lib-unit-tests.sh", _EXEMPT)
    _suite(tmp_path, "notes.sh", _EXEMPT)

    names = [
        path.name for path in script_and_framework_tests._discover(_context(tmp_path))
    ]

    assert names == [
        "test-lib-unit-tests.sh",
        "alpha-tests.sh",
        "zeta-tests.sh",
    ]


def test_a_passing_suite_with_a_tally_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A clean tally and a zero exit agree, so the suite is not reported."""
    _git(monkeypatch)
    path = _suite(tmp_path, "alpha-tests.sh", _PASSING)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=0, stdout=_TALLY, stderr=""
        ),
    )

    assert script_and_framework_tests._run_suite(_context(tmp_path), path) is None


def test_a_silent_suite_is_reported_by_the_tally(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A suite that exits 0 without its tally crashed, and says so."""
    _git(monkeypatch)
    path = _suite(tmp_path, "alpha-tests.sh", _SILENT)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=0, stdout="checking\n", stderr=""
        ),
    )

    assert (
        script_and_framework_tests._run_suite(_context(tmp_path), path)
        == "crashed before tally (exit 0)"
    )


def test_a_exempt_suite_is_judged_by_its_exit_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A suite that never sources the library promised no tally."""
    _git(monkeypatch)
    path = _suite(tmp_path, "alpha-tests.sh", _EXEMPT)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=0, stdout="", stderr=""
        ),
    )

    assert script_and_framework_tests._run_suite(_context(tmp_path), path) is None


def test_the_failure_report_names_the_suite_and_its_capture(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing suite's tally reason and its tail both reach the report."""
    _git(monkeypatch)
    path = _suite(tmp_path, "alpha-tests.sh", _PASSING)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=1, stdout="one\n", stderr="two\n"
        ),
    )

    assert (
        script_and_framework_tests._run_suite(_context(tmp_path), path)
        == "crashed before tally (exit 1)"
    )
    captured = capsys.readouterr()
    assert "FAILED script tests: alpha-tests.sh" in captured.err
    assert "  | one" in captured.err


def test_a_quiet_run_still_shows_a_failing_suite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--quiet`` drops a passing suite's output, never a failing one's."""
    _git(monkeypatch)
    path = _suite(tmp_path, "alpha-tests.sh", _PASSING)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=1, stdout="", stderr=""
        ),
    )
    context = _context(tmp_path)
    quiet = replace(context, quiet=True)

    assert script_and_framework_tests._run_suite(quiet, path) is not None
    assert "FAILED script tests: alpha-tests.sh" in capsys.readouterr().err


def test_the_run_reports_a_suite_wall_time_table(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every suite's wall time is listed slowest first, so the cost is visible."""
    _git(monkeypatch)
    _suite(tmp_path, "alpha-tests.sh", _EXEMPT)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=0, stdout="", stderr=""
        ),
    )

    assert script_and_framework_tests.run(_context(tmp_path), ()) == 0

    out = capsys.readouterr().out
    assert "suite wall times (slowest first):" in out
    assert "alpha-tests.sh" in out


def test_the_run_names_a_suite_that_outlives_the_deadline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The suite holding the deadline is named, unlike the step's generic timeout.

    The suites share the step's deadline, so a hang in one of them used to end
    the step with a message that named nothing, and that is where the culprit
    stayed invisible. This drives the real child, so the deadline itself is what
    ends it.
    """
    _suite(tmp_path, "alpha-hangs-tests.sh", _HANGING)
    _suite(tmp_path, "zeta-tests.sh", _EXEMPT)
    context = replace(_context(tmp_path), deadline=time.monotonic() + 0.5)

    assert script_and_framework_tests.run(context, ()) == 1

    captured = capsys.readouterr()
    assert "running alpha-hangs-tests.sh" in captured.out
    assert "FAILED script tests:" in captured.err
    assert "alpha-hangs-tests.sh (timed out after" in captured.out
    assert "discovered suites not run: 1" in captured.out


def test_the_run_names_every_failed_suite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A run with two failing suites exits 1 and lists both paths."""
    _git(monkeypatch)
    _suite(tmp_path, "alpha-tests.sh", _EXEMPT)
    _suite(tmp_path, "beta-tests.sh", _EXEMPT)
    monkeypatch.setattr(
        script_and_framework_tests,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=2, stdout="", stderr=""
        ),
    )

    assert script_and_framework_tests.run(_context(tmp_path), ()) == 1
    captured = capsys.readouterr()
    assert "FAILED script tests:" in captured.err
    assert "alpha-tests.sh" in captured.err
    assert "beta-tests.sh" in captured.err

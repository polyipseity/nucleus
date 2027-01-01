"""Tests for the step label writer and the F4 summary table."""

from pathlib import Path

import pytest

from nucleus.core import output
from nucleus.core.cli import render_help
from nucleus.core.output import Palette
from nucleus.core.steps import Outcome, Reporter, Status, Step
from nucleus.core.steps import report as steps_report
from nucleus_check import cli as check_cli
from nucleus_check import report as check_report
from nucleus_check.registration import StepContext
from nucleus_check.report import print_step_message, print_summary
from nucleus_test import cli as test_cli
from nucleus_test import report as test_report
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""A palette that writes no escape bytes, so the expected output is plain text."""
_PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)


def _pass(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Pass without writing anything."""
    return 0


def _step(number: int, name: str, step_id: str = "") -> Step[StepContext]:
    """Return a step record that names no real file."""
    return Step(number=number, name=name, run=_pass, id=step_id)


def _context(tmp_path: Path, label: str) -> StepContext:
    """Return a step context carrying ``label``."""
    return StepContext(
        number=1,
        label=label,
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        has_args=False,
        deadline=None,
        shell_paths=(),
        powershell_paths=(),
        packer_paths=(),
        nix_paths=(),
        cached_nix_paths=(),
        cached_yaml_paths=(),
        cached_json_paths=(),
        cached_shell_paths=(),
    )


def _test_context(tmp_path: Path, label: str) -> RunContext:
    """Return a test step context carrying ``label``."""
    return RunContext(
        number=3,
        label=label,
        repo_root=tmp_path,
        wave=tmp_path,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )


def test_step_body_line_carries_check_or_test_label(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A check or test step body line is prefixed with the step's own label."""
    print_step_message(_context(tmp_path, "check[02 PowerShell syntax]"), "body line")

    captured = capsys.readouterr()
    assert captured.out == "check[02 PowerShell syntax]: body line\n"
    assert captured.err == ""

    test_report.print_step_message(
        _test_context(tmp_path, "test[03 Python tests with pytest]"), "body line"
    )

    captured = capsys.readouterr()
    assert captured.out == "test[03 Python tests with pytest]: body line\n"
    assert captured.err == ""


def test_check_and_test_no_longer_have_sections_or_f2_markers() -> None:
    """The removed section, capture, marker, and verbose APIs are gone everywhere."""
    for name in ("header", "capture", "marker", "marker_text", "raw", "step_output"):
        assert not hasattr(Reporter, name)
    assert not hasattr(steps_report, "Headers")
    assert not hasattr(steps_report, "section_title")
    assert not hasattr(output, "format_section")
    assert not hasattr(output, "format_step_marker")
    assert not hasattr(output, "section_title")
    for module in (check_report, test_report):
        assert not hasattr(module, "print_section")
        assert not hasattr(module, "print_marker")
    for spec in (check_cli.COMMAND_SPEC, test_cli.COMMAND_SPEC):
        usage = render_help(spec)
        assert "--verbose" not in usage
        assert "--no-verbose" not in usage


def test_the_table_aligns_the_verdicts_and_the_durations(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each row's number, glyph, duration, and name land in their own columns."""
    outcomes = (
        Outcome(step=_step(1, "One"), status=Status.PASS, detail="", seconds=1.234),
        Outcome(
            step=_step(2, "Two"), status=Status.SKIP, detail="not-selected", seconds=0.0
        ),
        Outcome(
            step=_step(3, "Three", "three"),
            status=Status.FAIL,
            detail="exited with status 3",
            seconds=2.5,
        ),
    )

    print_summary(outcomes, paint=_PLAIN, wall_seconds=4.0)

    captured = capsys.readouterr()
    assert captured.out == (
        "\n"
        "  step  1  ✓   1.234 s  One\n"
        "  step  2  –         –  Two\n"
        "  step  3  ✗   2.500 s  Three\n"
        "\n"
        "  sum of steps:  3.734 s\n"
        "  wall clock:    4.000 s\n"
        "\n"
        "  Failed steps: 03 Three\n"
    )
    assert captured.err == "check: error: some checks failed: steps 03 Three\n"


def test_a_run_without_a_failure_closes_with_the_success_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A table with no red row ends with the success line."""
    outcomes = (
        Outcome(step=_step(1, "One"), status=Status.PASS, detail="", seconds=0.5),
        Outcome(
            step=_step(2, "Two"), status=Status.SKIP, detail="not-selected", seconds=0.0
        ),
    )

    print_summary(outcomes, paint=_PLAIN, wall_seconds=1.0)

    captured = capsys.readouterr()
    assert captured.out.endswith("check: all checks passed.\n")
    assert captured.err == ""

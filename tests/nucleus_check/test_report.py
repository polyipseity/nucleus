"""Tests for the F3 header and the F4 summary table."""

import pytest

from nucleus.core.output import Palette
from nucleus.core.steps import Outcome, Status, Step
from nucleus_check.registration import StepContext
from nucleus_check.report import print_header, print_summary

"""Public API of this test module (empty)."""
__all__ = ()

"""A palette that writes no escape bytes, so the expected output is plain text."""
_PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)


def _pass(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Pass without writing anything."""
    return 0


def _step(number: int, name: str) -> Step[StepContext]:
    """Return a step record that names no real file."""
    return Step(number=number, name=name, run=_pass)


def test_the_header_is_a_blank_line_then_a_bold_cyan_section(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The F3 line carries the number and the name, bold and cyan."""
    print_header(_step(1, "One"), Palette(stdout_enabled=True, stderr_enabled=False))

    captured = capsys.readouterr()
    assert captured.out == "\n\x1b[1m\x1b[36m=== [01] One ===\x1b[0m\n"
    assert captured.err == ""


def test_the_header_names_why_a_step_did_not_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A skipped step's header carries the runner's reason after the title."""
    print_header(_step(10, "Completions"), _PLAIN, state="not applicable (mode: full)")

    captured = capsys.readouterr()
    assert captured.out == ("\n=== [10] Completions === not applicable (mode: full)\n")
    assert captured.err == ""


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
            step=_step(3, "Three"),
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
        "  Failed steps: 3\n"
    )
    assert captured.err == "check: error: some checks failed: steps 3\n"


def test_a_run_without_a_failure_closes_with_the_success_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A table with no red row ends with the shell runner's success line."""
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

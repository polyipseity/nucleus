"""Behavioural tests for `nucleus.core.steps.runner`."""

from collections.abc import Callable, Sequence

import pytest

from nucleus.core.output import Palette
from nucleus.core.steps.registry import Mode, Outcome, Status, Step
from nucleus.core.steps.report import Reporter
from nucleus.core.steps.runner import Order, Policy, run

"""Public API of this test module (empty)."""
__all__ = ()

"""The reporter these tests read, which carries the ``probe`` command label."""
_REPORTER = Reporter("probe")

"""The step context these tests pass, which no body reads."""
_CONTEXT = None

"""The policy a dispatch uses when the test sets none."""
_DEFAULT_POLICY = Policy()


def _step(
    number: int,
    name: str = "Step",
    *,
    visited: list[int] | None = None,
    step_id: str = "",
    mode: Mode = Mode.ANY,
    requires: tuple[str, ...] = (),
    multiplier: float = 1.0,
) -> Step[None]:
    """Return a step whose body records its own dispatch."""
    log: list[int] = [] if visited is None else visited

    def body(_context: None, _paths: tuple[str, ...]) -> int:
        """Record the dispatch and report success."""
        log.append(number)
        return 0

    return Step(
        number=number,
        name=name,
        run=body,
        id=step_id,
        mode=mode,
        requires=requires,
        multiplier=multiplier,
    )


def _execute(
    codes: dict[int, int] | None = None,
) -> Callable[[Step[None], float | None], Outcome[None]]:
    """Return an execution callback that answers without a child process."""

    def run_one(step: Step[None], _timeout: float | None) -> Outcome[None]:
        """Answer one step, running its body when the test sets no code."""
        code = step.run(_CONTEXT, ()) if codes is None else codes.get(step.number, 0)
        status = Status.PASS if code == 0 else Status.FAIL
        detail = "" if code == 0 else f"exited with status {code}"
        return Outcome(step=step, status=status, detail=detail, seconds=0.0)

    return run_one


def _dispatch(
    steps: Sequence[Step[None]],
    chosen: Sequence[Step[None]],
    *,
    explicit: bool = False,
    scoped: bool = False,
    policy: Policy = _DEFAULT_POLICY,
    codes: dict[int, int] | None = None,
    unmet: Callable[[str], bool] = lambda _token: False,
) -> int:
    """Run one dispatch and return its exit code."""
    return run(
        steps,
        chosen,
        explicit=explicit,
        scoped=scoped,
        base_timeout=None,
        execute=_execute(codes),
        reporter=_REPORTER,
        policy=policy,
        unmet=unmet,
    )


def test_run_dispatches_in_number_order(capsys: pytest.CaptureFixture[str]) -> None:
    """The default policy follows the step number, not the sequence it got."""
    visited: list[int] = []
    steps = (
        _step(2, "Two", visited=visited),
        _step(1, "One", visited=visited),
    )
    code = _dispatch(steps, tuple(reversed(steps)))
    assert code == 0
    assert visited == [1, 2]


def test_run_honours_the_selection_order(capsys: pytest.CaptureFixture[str]) -> None:
    """``check`` asks for the caller's order, so the chosen sequence decides."""
    visited: list[int] = []
    steps = (
        _step(1, "One", visited=visited),
        _step(2, "Two", visited=visited),
    )
    code = _dispatch(
        steps,
        (steps[1], steps[0]),
        policy=Policy(order=Order.SELECTED),
    )
    assert code == 0
    assert visited == [2, 1]


def test_a_skip_reason_closes_the_run_as_a_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A step the scope excludes reports its reason and never fails the run."""
    visited: list[int] = []
    steps = (_step(1, "One", visited=visited, mode=Mode.FULL),)
    code = _dispatch(steps, steps, scoped=True)
    assert code == 0
    assert visited == []
    out = capsys.readouterr().out
    assert "probe[01 One]: not applicable (mode: full)" in out
    assert "  step  1  –" in out


def test_an_explicitly_selected_step_runs_whatever_its_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--only-steps`` wins over the mode."""
    visited: list[int] = []
    steps = (_step(1, "One", visited=visited, mode=Mode.FULL),)
    code = _dispatch(steps, steps, explicit=True, scoped=True)
    assert code == 0
    assert visited == [1]
    assert "not applicable" not in capsys.readouterr().out


def test_an_unmet_prerequisite_skips_the_step(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A declared prerequisite the run cannot satisfy reports its own reason."""
    visited: list[int] = []
    steps = (_step(1, "One", visited=visited, requires=("nix",)),)
    code = _dispatch(steps, steps, unmet=lambda _token: True)
    assert code == 0
    assert visited == []
    assert "not applicable (requires: nix)" in capsys.readouterr().out


def test_skip_line_carries_step_label(capsys: pytest.CaptureFixture[str]) -> None:
    """Each skip reason prints as an F1 line under its step's own label."""
    steps = (
        _step(1, "One", mode=Mode.FULL),
        _step(2, "Two", requires=("probe",)),
    )
    code = _dispatch(steps, steps, scoped=True, unmet=lambda token: token == "probe")
    assert code == 0
    out = capsys.readouterr().out
    assert "probe[01 One]: not applicable (mode: full)" in out
    assert "probe[02 Two]: not applicable (requires: probe)" in out


def test_failed_step_table_and_failure_line_name_steps(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The table rows name each step and the failure line names every failed one."""
    steps = (_step(1, "One"), _step(2, "Two"))
    code = _dispatch(steps, steps, policy=Policy(fail_fast=False), codes={1: 2, 2: 3})
    captured = capsys.readouterr()
    assert code == 1
    assert "  step  1  ✗   0.000 s  One" in captured.out
    assert "  step  2  ✗   0.000 s  Two" in captured.out
    assert "probe: error: some checks failed: steps 01 One, 02 Two" in captured.err
    assert "  Failed steps: 01 One, 02 Two" in captured.out


def test_runner_summary_table_is_unchanged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The F4 table bytes and totals stay as the two commands already print them."""
    outcomes = (
        Outcome(step=_step(1, "One"), status=Status.PASS, detail="", seconds=1.0),
        Outcome(
            step=_step(2, "Two"),
            status=Status.SKIP,
            detail="not-selected",
            seconds=0.0,
        ),
        Outcome(
            step=_step(3, "Three", step_id="three"),
            status=Status.FAIL,
            detail="exited with status 3",
            seconds=0.25,
        ),
    )

    _REPORTER.summary(
        outcomes,
        paint=Palette(stdout_enabled=False, stderr_enabled=False),
        wall_seconds=1.5,
    )

    captured = capsys.readouterr()
    assert captured.out == (
        "\n"
        "  step  1  ✓   1.000 s  One\n"
        "  step  2  –         –  Two\n"
        "  step  3  ✗   0.250 s  Three\n"
        "\n"
        "  sum of steps:  1.250 s\n"
        "  wall clock:    1.500 s\n"
        "\n"
        "  Failed steps: 03 three\n"
    )
    assert captured.err == "probe: error: some checks failed: steps 03 three\n"


def test_fail_fast_stops_at_the_first_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--fail-fast`` dispatches nothing after the failing step."""
    steps = (_step(1, "One"), _step(2, "Two"))
    code = _dispatch(steps, steps, policy=Policy(fail_fast=True), codes={1: 3})
    assert code == 1
    captured = capsys.readouterr()
    assert "probe: error: some checks failed: steps 01 One" in captured.err
    assert "  Failed steps: 01 One" in captured.out


def test_no_fail_fast_reaches_the_summary_with_every_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without fail-fast, every step runs and the summary lists each failure."""
    steps = (_step(1, "One"), _step(2, "Two"))
    code = _dispatch(steps, steps, policy=Policy(fail_fast=False), codes={1: 2, 2: 3})
    assert code == 1
    captured = capsys.readouterr()
    assert "probe: error: some checks failed: steps 01 One, 02 Two" in captured.err
    assert "  Failed steps: 01 One, 02 Two" in captured.out


def test_base_timeout_scales_through_the_step_multiplier(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scaled deadline reaches the execution callback, not the raw base."""
    seen: list[float | None] = []

    def execute(step: Step[None], timeout: float | None) -> Outcome[None]:
        """Record the deadline the loop computed."""
        seen.append(timeout)
        return Outcome(step=step, status=Status.PASS, detail="", seconds=0.0)

    steps = (_step(1, "One", multiplier=2.0),)
    run(
        steps,
        steps,
        explicit=False,
        scoped=False,
        base_timeout=10.0,
        execute=execute,
        reporter=_REPORTER,
        policy=Policy(),
    )
    assert seen == [20.0]


def test_test_progress_lines_carry_step_label_and_quiet_hides_only_progress_and_success(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``test`` progress is step-labelled and quiet suppresses only progress and verdict."""
    step = _step(1, "One", step_id="one")
    run(
        (step,),
        (step,),
        explicit=False,
        scoped=False,
        base_timeout=None,
        execute=_execute(),
        reporter=_REPORTER,
        policy=Policy(order=Order.NUMBER, progress=True),
    )
    captured = capsys.readouterr()
    assert "probe[01 one]: started" in captured.out
    assert "probe[01 one]: finished (0.000 s)" in captured.out
    assert "probe: all checks passed." in captured.out

    run(
        (step,),
        (step,),
        explicit=False,
        scoped=False,
        base_timeout=None,
        execute=_execute(),
        reporter=_REPORTER,
        policy=Policy(order=Order.NUMBER, progress=True, quiet=True),
    )
    quiet_out = capsys.readouterr().out
    assert "started" not in quiet_out
    assert "finished (" not in quiet_out
    assert "all checks passed." not in quiet_out
    assert "step  1" in quiet_out
    assert "sum of steps:" in quiet_out
    assert "wall clock:" in quiet_out


def test_quiet_keeps_skip_and_failure_lines(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--quiet`` never suppresses skip or failure lines."""
    steps = (_step(1, "One", mode=Mode.FULL), _step(2, "Two", step_id="two"))
    code = _dispatch(
        steps,
        steps,
        scoped=True,
        policy=Policy(progress=True, quiet=True),
        codes={2: 3},
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "probe[01 One]: not applicable (mode: full)" in captured.out
    assert "  step  1  –" in captured.out
    assert "probe[02 two]: started" not in captured.out
    assert "probe[02 two]: finished (" not in captured.out
    assert "probe: error: some checks failed: steps 02 two" in captured.err
    assert "  Failed steps: 02 two" in captured.out

"""Behavioural tests for `nucleus.core.steps.runner`."""

from collections.abc import Callable, Sequence

import pytest

from nucleus.core.steps.registry import Mode, Outcome, Status, Step
from nucleus.core.steps.report import Capture, Reporter, section_title
from nucleus.core.steps.runner import Headers, Order, Policy, run

"""Public API of this test module (empty)."""
__all__ = ()

"""The reporter these tests read, which never marks a line."""
_REPORTER = Reporter("probe", marker=False)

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
) -> Callable[[Step[None], float | None], tuple[Outcome[None], Capture]]:
    """Return an execution callback that answers without a child process."""

    def run_one(
        step: Step[None], _timeout: float | None
    ) -> tuple[Outcome[None], Capture]:
        """Answer one step, running its body when the test sets no code."""
        code = step.run(_CONTEXT, ()) if codes is None else codes.get(step.number, 0)
        status = Status.PASS if code == 0 else Status.FAIL
        detail = "" if code == 0 else f"exited with status {code}"
        return (
            Outcome(step=step, status=status, detail=detail, seconds=0.0),
            Capture(header=section_title(step), lines=(f"body {step.number:02d}",)),
        )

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
    verbose_ids: Sequence[str] = (),
    replay: Callable[[Outcome[None], Capture], bool] | None = None,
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
        verbose_ids=verbose_ids,
        replay=replay,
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


def test_run_honours_the_selection_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``check`` asks for the caller's order, so the chosen sequence decides."""
    visited: list[int] = []
    steps = (
        _step(1, "One", visited=visited),
        _step(2, "Two", visited=visited),
    )
    code = _dispatch(
        steps,
        (steps[1], steps[0]),
        policy=Policy(order=Order.SELECTED, headers=Headers.INLINE),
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
    assert "=== [01] One === not applicable (mode: full)" in out
    assert "  step  1  –" in out


def test_an_explicitly_selected_step_runs_whatever_its_mode(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--only-steps`` wins over the mode, as the shell runner's order did."""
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


def test_fail_fast_stops_at_the_first_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--fail-fast`` dispatches nothing after the failing step."""
    steps = (_step(1, "One"), _step(2, "Two"))
    code = _dispatch(steps, steps, policy=Policy(fail_fast=True), codes={1: 3})
    assert code == 1
    captured = capsys.readouterr()
    assert "probe: error: some checks failed: steps 1" in captured.err
    assert "  Failed steps: 1" in captured.out


def test_no_fail_fast_reaches_the_summary_with_every_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without fail-fast, every step runs and the summary lists each failure."""
    steps = (_step(1, "One"), _step(2, "Two"))
    code = _dispatch(steps, steps, policy=Policy(fail_fast=False), codes={1: 2, 2: 3})
    assert code == 1
    captured = capsys.readouterr()
    assert "probe: error: some checks failed: steps 1 2" in captured.err
    assert "  Failed steps: 1 2" in captured.out


def test_a_capture_is_replayed_when_the_rule_asks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The summary carries the captures its rule selects, header first."""
    steps = (_step(1, "One"),)
    code = _dispatch(
        steps,
        steps,
        policy=Policy(capture=True),
        replay=lambda _outcome, _capture: True,
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "=== [01] One ===" in out
    assert "body 01" in out


def test_a_capture_the_rule_refuses_is_not_replayed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A passing capture the rule discards never reaches the summary."""
    steps = (_step(1, "One"),)
    code = _dispatch(
        steps,
        steps,
        policy=Policy(capture=True),
        replay=lambda _outcome, _capture: False,
    )
    assert code == 0
    assert "body 01" not in capsys.readouterr().out


def test_verbose_streams_a_capture_as_the_step_ends(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--verbose`` writes the capture on stderr under the step's marker."""
    steps = (_step(1, "One", step_id="one"),)
    code = _dispatch(
        steps,
        steps,
        policy=Policy(capture=True),
        verbose_ids=("one",),
    )
    assert code == 0
    assert "body 01" in capsys.readouterr().err


def test_a_wildcard_streams_every_step(capsys: pytest.CaptureFixture[str]) -> None:
    """Bare ``--verbose`` names the wildcard, not every id in turn."""
    steps = (_step(1, "One", step_id="one"), _step(2, "Two", step_id="two"))
    code = _dispatch(steps, steps, policy=Policy(capture=True), verbose_ids=("*",))
    assert code == 0
    error = capsys.readouterr().err
    assert "body 01" in error
    assert "body 02" in error


def test_base_timeout_scales_through_the_step_multiplier(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scaled deadline reaches the execution callback, not the raw base."""
    seen: list[float | None] = []

    def execute(
        step: Step[None], timeout: float | None
    ) -> tuple[Outcome[None], Capture]:
        """Record the deadline the loop computed."""
        seen.append(timeout)
        return (
            Outcome(step=step, status=Status.PASS, detail="", seconds=0.0),
            Capture(header=section_title(step), lines=()),
        )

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

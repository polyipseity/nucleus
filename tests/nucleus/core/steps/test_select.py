"""Behavioural tests for `nucleus.core.steps.select`."""

import pytest

from nucleus.core.steps.registry import Mode, Step
from nucleus.core.steps.select import UsageError, scoped_run, select, skip_state

"""Public API of this test module (empty)."""
__all__ = ()


def _step(
    number: int,
    step_id: str,
    *,
    mode: Mode = Mode.ANY,
    requires: tuple[str, ...] = (),
) -> Step[None]:
    """Return a fixture step carrying the declarations a test inspects."""

    def body(_context: None, _paths: tuple[str, ...]) -> int:
        """Pass without writing anything."""
        return 0

    return Step(
        number=number,
        name=step_id.title(),
        run=body,
        id=step_id,
        mode=mode,
        requires=requires,
    )


@pytest.mark.parametrize(
    ("scoped", "paths", "expected"),
    [
        (False, (), False),
        (False, ("src",), True),
        (True, (), True),
        (True, ("src",), True),
    ],
)
def test_scoped_run_narrows_for_a_flag_or_a_path(
    scoped: bool, paths: tuple[str, ...], expected: bool
) -> None:
    """A flag and a path both narrow a run, and the flag wins with no path."""
    assert scoped_run(scoped, paths) is expected


def test_select_keeps_the_callers_order() -> None:
    """The ids run in the order the caller wrote them, not the order they registered."""
    steps = (_step(1, "one"), _step(2, "two"))

    assert [
        step.id
        for step in select(steps, ("two", "one"), key=lambda s: s.id, label="id")
    ] == [
        "two",
        "one",
    ]


def test_select_runs_a_repeated_id_once() -> None:
    """A repeated id is selected once, however many times it is named."""
    steps = (_step(1, "one"),)

    assert len(select(steps, ("one", "one"), key=lambda s: s.id, label="id")) == 1


def test_select_names_the_unknown_id_and_the_known_ones() -> None:
    """An id that names no step is a usage error listing the ids that exist."""
    steps = (_step(1, "one"), _step(2, "two"))

    with pytest.raises(UsageError) as raised:
        select(steps, ("three",), key=lambda s: s.id, label="id")

    assert str(raised.value) == (
        "unknown step id 'three' in --only-steps (known: one, two)"
    )


def test_a_full_tree_step_is_skipped_when_the_run_is_scoped() -> None:
    """``mode: full`` means the step needs a whole-tree run."""
    step = _step(1, "one", mode=Mode.FULL)

    assert skip_state(step, scoped=True) == "not applicable (mode: full)"
    assert skip_state(step, scoped=False) is None


def test_a_scoped_step_is_skipped_when_the_run_is_not() -> None:
    """``mode: scoped`` means the step needs the caller's paths."""
    step = _step(1, "one", mode=Mode.SCOPED)

    assert skip_state(step, scoped=False) == "not applicable (mode: scoped)"
    assert skip_state(step, scoped=True) is None


def test_an_unmet_prerequisite_skips_the_step() -> None:
    """A prerequisite the predicate reports unsatisfied is the reason, not the mode."""
    step = _step(4, "four", requires=("sops-machine-key",))

    assert skip_state(step, scoped=False, unmet=lambda _token: True) == (
        "not applicable (requires: sops-machine-key)"
    )
    assert skip_state(step, scoped=False, unmet=lambda _token: False) is None

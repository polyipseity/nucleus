"""Tests for step selection, the skip reason, and the machine key path."""

from pathlib import Path

import pytest

from nucleus.core.platform_ import Host, current_host
from nucleus_test.registration import Mode, Registered, RunContext
from nucleus_test.steps import UsageError, machine_key_path, select, skip_state

"""Public API of this test module (empty)."""
__all__ = ()

"""The platform token, so a Windows run can skip the override it ignores."""
_WINDOWS = current_host() is Host.WINDOWS


def _step(
    number: int,
    step_id: str,
    *,
    mode: Mode = Mode.ANY,
    requires: str = "none",
) -> Registered:
    """Return a fixture step carrying the declarations a test inspects."""

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Pass without writing anything."""
        return 0

    return Registered(
        number=number,
        step_id=step_id,
        name=step_id.title(),
        run=body,
        mode=mode,
        requires=requires,
    )


def test_select_keeps_the_callers_order() -> None:
    """The ids run in the order the caller wrote them, not the order they registered."""
    steps = (_step(1, "one"), _step(2, "two"))

    assert [step.step_id for step in select(steps, ("two", "one"))] == ["two", "one"]


def test_select_runs_a_repeated_id_once() -> None:
    """A repeated id is one step, as ``validate_only_steps`` reported."""
    steps = (_step(1, "one"),)

    assert len(select(steps, ("one", "one"))) == 1


def test_select_names_the_unknown_id_and_the_known_ones() -> None:
    """An id that names no step is a usage error listing the ids that exist."""
    steps = (_step(1, "one"), _step(2, "two"))

    with pytest.raises(UsageError) as raised:
        select(steps, ("three",))

    assert str(raised.value) == (
        "unknown step id 'three' in --only-steps (known: one, two)"
    )


def test_a_full_tree_step_is_skipped_when_the_run_is_scoped() -> None:
    """``mode: full`` means the step needs a whole-tree run."""
    step = _step(1, "one", mode=Mode.FULL)

    assert skip_state(step, has_args=True) == "not applicable (mode: full)"
    assert skip_state(step, has_args=False) is None


def test_a_scoped_step_is_skipped_when_the_run_is_not() -> None:
    """``mode: scoped`` means the step needs the caller's paths."""
    step = _step(1, "one", mode=Mode.SCOPED)

    assert skip_state(step, has_args=False) == "not applicable (mode: scoped)"
    assert skip_state(step, has_args=True) is None


def test_a_missing_machine_key_skips_the_prerequisite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The ``sops-machine-key`` prerequisite is the key file's presence."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(tmp_path / "absent.txt"))
    step = _step(4, "four", requires="sops-machine-key")

    state = skip_state(step, has_args=False)

    assert state == "not applicable (requires: sops-machine-key)"


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_a_present_machine_key_lets_the_step_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A key the caller supplied satisfies the prerequisite."""
    key = tmp_path / "machine.txt"
    key.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(key))
    step = _step(4, "four", requires="sops-machine-key")

    assert skip_state(step, has_args=False) is None


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_machine_key_path_honours_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The CI override wins over the managed SYSTEM path."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(tmp_path / "key.txt"))

    assert machine_key_path() == tmp_path / "key.txt"


@pytest.mark.skipif(_WINDOWS, reason="the override is ignored on Windows")
def test_machine_key_path_ignores_an_empty_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty override is not a path, so the managed location is used."""
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", "")

    assert machine_key_path().name == "machine.txt"
    assert machine_key_path().is_absolute()

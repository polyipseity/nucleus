"""Tests for the Python step registry and the context a body receives."""

import time
from pathlib import Path

import pytest

from nucleus_check.registration import StepContext, register_step, registered
from tests.nucleus_check._steps import isolated_registry, make_context

"""Public API of this test module (empty)."""
__all__ = ()


def test_registration_returns_the_steps_in_number_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The table reads in step order whatever order the modules register in."""
    isolated_registry(monkeypatch)

    def second(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the later step's body."""
        return 1

    def first(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the earlier step's body."""
        return 0

    register_step(2, "Second", second)
    register_step(1, "First", first)

    steps = registered()

    assert tuple(step.number for step in steps) == (1, 2)
    assert tuple(step.name for step in steps) == ("First", "Second")
    assert steps[0].run is first


def test_a_duplicate_number_is_refused_and_names_the_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two Python steps cannot claim one number, so neither shadows the other."""
    isolated_registry(monkeypatch)

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for a step body."""
        return 0

    register_step(1, "First", body)

    with pytest.raises(
        ValueError, match="step number 01 is already registered by 'First'"
    ):
        register_step(1, "Other", body)

    assert tuple(step.name for step in registered()) == ("First",)


@pytest.mark.parametrize(
    ("number", "name", "message"),
    (
        (0, "Zero", "step number must be 1-99"),
        (100, "Big", "step number must be 1-99"),
        (1, "", "step name must not be empty"),
    ),
)
def test_an_invalid_declaration_is_refused(
    monkeypatch: pytest.MonkeyPatch, number: int, name: str, message: str
) -> None:
    """A number or name the runner cannot report fails at registration."""
    isolated_registry(monkeypatch)

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for a step body."""
        return 0

    with pytest.raises(ValueError, match=message):
        register_step(number, name, body)

    assert registered() == ()


def test_the_context_reports_the_time_left_before_its_deadline(tmp_path: Path) -> None:
    """A step with a deadline sees how long it may still run."""
    context = make_context(tmp_path, deadline=time.monotonic() + 60)

    remaining = context.remaining()

    assert remaining is not None
    assert 0 < remaining <= 60


def test_the_context_without_a_deadline_reports_no_time_left(tmp_path: Path) -> None:
    """A run that set no deadline hands the step an unlimited budget."""
    assert make_context(tmp_path).remaining() is None


def test_the_context_gives_a_child_the_runs_root_and_nix_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child the step starts reads the checkout from the step's own context."""
    monkeypatch.setenv("NUCLEUS_STEP_MARKER", "kept")
    context = make_context(tmp_path)

    environment = context.environment()

    assert environment["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert environment["NIX_CONFIG"] == ""
    assert environment["NUCLEUS_STEP_MARKER"] == "kept"

"""Tests for the check command's step table and the context a body receives."""

import time
from pathlib import Path

import pytest

from nucleus_check.registration import StepContext, registered

"""Public API of this test module (empty)."""
__all__ = ()


def test_registration_returns_the_ported_steps_in_number_order() -> None:
    """The table reads in step order, so a header and a row never disagree."""
    steps = registered()

    assert tuple(step.number for step in steps) == (
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        10,
        11,
        12,
        13,
        15,
        16,
        17,
    )


def test_the_context_reports_the_time_left_before_its_deadline(tmp_path: Path) -> None:
    """A step with a deadline sees how long it may still run."""
    context = _context(tmp_path, deadline=time.monotonic() + 60)

    remaining = context.remaining()

    assert remaining is not None
    assert 0 < remaining <= 60


def test_the_context_without_a_deadline_reports_no_time_left(tmp_path: Path) -> None:
    """A run that set no deadline hands the step an unlimited budget."""
    assert _context(tmp_path).remaining() is None


def test_the_context_gives_a_child_the_runs_root_and_nix_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child the step starts reads the checkout from the step's own context."""
    monkeypatch.setenv("NUCLEUS_STEP_MARKER", "kept")
    context = _context(tmp_path)

    environment = context.environment()

    assert environment["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert environment["NIX_CONFIG"] == ""
    assert environment["NUCLEUS_STEP_MARKER"] == "kept"


def _context(tmp_path: Path, *, deadline: float | None = None) -> StepContext:
    """Return a step context under ``tmp_path`` with nothing else set."""
    return StepContext(
        number=1,
        label="check[01 Code formatting and linting]",
        repo_root=tmp_path,
        wave=tmp_path / "wave",
        nix_config="",
        has_args=False,
        deadline=deadline,
        shell_paths=(),
        powershell_paths=(),
        packer_paths=(),
        nix_paths=(),
        cached_nix_paths=(),
        cached_yaml_paths=(),
        cached_json_paths=(),
        cached_shell_paths=(),
    )

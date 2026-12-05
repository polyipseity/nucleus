"""Tests for the check command's discovery of its step table."""

from pathlib import Path

import pytest

from nucleus.core.steps import Step
from nucleus_check.discovery import DiscoveryError, discover
from nucleus_check.registration import StepContext

"""Public API of this test module (empty)."""
__all__ = ()


def _body(_context: StepContext, _paths: tuple[str, ...]) -> int:
    """Pass without writing anything."""
    return 0


def _step(number: int, name: str) -> Step[StepContext]:
    """Return a fixture step with no file behind it."""
    return Step(number=number, name=name, run=_body)


def test_discovery_returns_the_registered_steps_in_number_order(
    tmp_path: Path,
) -> None:
    """The table is the registry, ordered by number whatever order it registered in."""
    steps = discover(tmp_path, (_step(3, "Three"), _step(1, "One")))

    assert tuple(step.number for step in steps) == (1, 3)
    assert tuple(step.name for step in steps) == ("One", "Three")


def test_discovery_ignores_twins_and_non_step_files(tmp_path: Path) -> None:
    """A PowerShell twin, a helper, and an unnumbered step are not step files."""
    (tmp_path / "01-step.ps1").write_text("", encoding="utf-8")
    (tmp_path / "helper-program.awk").write_text("", encoding="utf-8")
    (tmp_path / "helper.sh").write_text("", encoding="utf-8")

    assert discover(tmp_path, (_step(1, "One"),)) == (_step(1, "One"),)


def test_discovery_refuses_a_numbered_shell_step(tmp_path: Path) -> None:
    """Nothing sources a step file any more, so one left behind is a hard error."""
    (tmp_path / "04-orphan.sh").write_text('register_step "x"\n', encoding="utf-8")

    with pytest.raises(DiscoveryError, match="04-orphan.sh") as raised:
        discover(tmp_path)

    assert "no Python body" in str(raised.value)


def test_discovery_refuses_a_directory_named_like_a_step(tmp_path: Path) -> None:
    """A directory named like a step is reported, not silently skipped."""
    (tmp_path / "04-directory.sh").mkdir()

    with pytest.raises(DiscoveryError, match="04-directory.sh"):
        discover(tmp_path)


def test_discovery_reports_a_missing_checks_directory(tmp_path: Path) -> None:
    """A directory that cannot be listed is one error naming the path."""
    missing = tmp_path / "no-such-directory"

    with pytest.raises(DiscoveryError, match="no-such-directory") as raised:
        discover(missing)

    assert "cannot be read" in str(raised.value)

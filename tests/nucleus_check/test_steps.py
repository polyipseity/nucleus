"""Tests for step discovery and ``--only-steps`` selection."""

from pathlib import Path

import pytest

from nucleus_check.steps import (
    DiscoveryError,
    UsageError,
    discover,
    function_of,
    select,
)
from tests.nucleus_check._steps import write_step

"""Public API of this test module (empty)."""
__all__ = ()


def test_discovery_orders_steps_by_their_file_number(tmp_path: Path) -> None:
    """Files discover in numeric order, not in directory order."""
    write_step(tmp_path, "10-late.sh", name="Late", function="run_late")
    write_step(tmp_path, "02-early.sh", name="Early", function="run_early")
    write_step(tmp_path, "07-mid.sh", name="Mid", function="run_mid")

    steps = discover(tmp_path)

    assert tuple(step.number for step in steps) == (2, 7, 10)
    assert tuple(step.name for step in steps) == ("Early", "Mid", "Late")
    assert function_of(steps[0]) == "run_early"


def test_discovery_ignores_twins_helpers_and_unnumbered_files(tmp_path: Path) -> None:
    """A PowerShell twin, a helper, and an unnumbered step are not discovered."""
    write_step(tmp_path, "01-step.sh", name="Step", function="run_step")
    (tmp_path / "01-step.ps1").write_text("", encoding="utf-8")
    (tmp_path / "repository-policy.awk").write_text("", encoding="utf-8")
    (tmp_path / "helper.sh").write_text("", encoding="utf-8")

    steps = discover(tmp_path)

    assert tuple(step.number for step in steps) == (1,)


def test_discovery_rejects_a_duplicate_number(tmp_path: Path) -> None:
    """Two files claiming one number are a hard error naming both files."""
    write_step(tmp_path, "01-first.sh", name="First", function="run_first")
    write_step(tmp_path, "01-second.sh", name="Second", function="run_second")

    with pytest.raises(DiscoveryError, match="01-second.sh") as raised:
        discover(tmp_path)

    assert "also declared by 01-first.sh" in str(raised.value)


def test_discovery_rejects_a_file_that_declares_no_step(tmp_path: Path) -> None:
    """An NN-prefixed file with no registration cannot be run as a step."""
    (tmp_path / "04-orphan.sh").write_text("echo orphan\n", encoding="utf-8")

    with pytest.raises(DiscoveryError, match="04-orphan.sh") as raised:
        discover(tmp_path)

    assert "no register_step declaration" in str(raised.value)


def test_discovery_rejects_a_malformed_declaration(tmp_path: Path) -> None:
    """A registration with the wrong argument count names the file."""
    (tmp_path / "01-bad.sh").write_text(
        'register_step "one" "Only two"\n', encoding="utf-8"
    )

    with pytest.raises(DiscoveryError, match="01-bad.sh") as raised:
        discover(tmp_path)

    assert "takes 3, 4, or 6 arguments" in str(raised.value)


@pytest.mark.parametrize("extra", ["2", "2 any"])
def test_discovery_rejects_the_timeout_and_scope_register_forms(
    tmp_path: Path, extra: str
) -> None:
    """The 7- and 8-argument forms are refused until the runner honours them."""
    (tmp_path / "01-scoped.sh").write_text(
        f'register_step "scoped" "Scoped" run_scoped posix any none {extra}\n',
        encoding="utf-8",
    )

    with pytest.raises(DiscoveryError, match="01-scoped.sh") as raised:
        discover(tmp_path)

    assert "timeout multiplier" in str(raised.value)
    assert "not supported yet" in str(raised.value)


def test_discovery_rejects_a_script_step_that_lost_its_mode_bit(
    tmp_path: Path,
) -> None:
    """A step that declares its own interpreter must carry the executable bit."""
    path = write_step(tmp_path, "01-mode.sh", name="Mode", function="run_mode")
    path.write_text(
        "#!/usr/bin/env bash\n" + path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    path.chmod(0o644)

    with pytest.raises(DiscoveryError, match="01-mode.sh") as raised:
        discover(tmp_path)

    assert "not executable" in str(raised.value)
    assert "0644" in str(raised.value)


def test_discovery_accepts_a_script_step_with_its_mode_bit(tmp_path: Path) -> None:
    """The same shebang declaration is discovered once the bit is set."""
    path = write_step(tmp_path, "01-mode.sh", name="Mode", function="run_mode")
    path.write_text(
        "#!/usr/bin/env bash\n" + path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    path.chmod(0o755)

    steps = discover(tmp_path)

    assert tuple(step.number for step in steps) == (1,)


def test_discovery_rejects_a_declared_number_that_differs_from_the_file(
    tmp_path: Path,
) -> None:
    """The four-argument form must agree with the file name that orders it."""
    (tmp_path / "01-mismatch.sh").write_text(
        'register_step "one" "02" "Mismatch" run_mismatch\n', encoding="utf-8"
    )

    with pytest.raises(DiscoveryError, match="01-mismatch.sh") as raised:
        discover(tmp_path)

    assert "declares step number 02, not 01" in str(raised.value)


def test_selection_follows_the_order_the_caller_gave(tmp_path: Path) -> None:
    """Selection runs the requested numbers in caller order, not numeric order."""
    write_step(tmp_path, "01-one.sh", name="One", function="run_one")
    write_step(tmp_path, "02-two.sh", name="Two", function="run_two")
    write_step(tmp_path, "03-three.sh", name="Three", function="run_three")

    chosen = select(discover(tmp_path), ("03", "01"))

    assert tuple(step.number for step in chosen) == (3, 1)


def test_selection_runs_a_repeated_number_once(tmp_path: Path) -> None:
    """A repeated number does not run its step twice."""
    write_step(tmp_path, "01-one.sh", name="One", function="run_one")

    chosen = select(discover(tmp_path), ("01", "01"))

    assert tuple(step.number for step in chosen) == (1,)


def test_selection_rejects_an_unknown_number(tmp_path: Path) -> None:
    """An unknown number is a usage error listing the known numbers."""
    write_step(tmp_path, "01-one.sh", name="One", function="run_one")

    with pytest.raises(UsageError, match="unknown step number '09'") as raised:
        select(discover(tmp_path), ("09",))

    assert "known: 01" in str(raised.value)


def test_selection_rejects_a_token_that_is_not_a_number(tmp_path: Path) -> None:
    """A step token like an ID is not accepted by the numbered surface."""
    write_step(tmp_path, "01-one.sh", name="One", function="run_one")

    with pytest.raises(UsageError, match="unknown step number 'one'"):
        select(discover(tmp_path), ("one",))

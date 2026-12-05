"""Tests for step discovery and ``--only-steps`` selection."""

from pathlib import Path

import pytest

from nucleus_check.registration import Mode, Registered, StepContext
from nucleus_check.steps import (
    DiscoveryError,
    Step,
    UsageError,
    discover,
    function_of,
    scoped_run,
    select,
    skip_state,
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


def test_discovery_rejects_an_empty_step_file(tmp_path: Path) -> None:
    """A name that matches the pattern but carries nothing is a hard error."""
    (tmp_path / "04-empty.sh").write_text("", encoding="utf-8")

    with pytest.raises(DiscoveryError, match="04-empty.sh") as raised:
        discover(tmp_path)

    assert "step file is empty" in str(raised.value)


def test_discovery_rejects_a_matching_name_that_is_not_a_regular_file(
    tmp_path: Path,
) -> None:
    """A directory named like a step is reported, not silently skipped."""
    (tmp_path / "04-directory.sh").mkdir()

    with pytest.raises(DiscoveryError, match="04-directory.sh") as raised:
        discover(tmp_path)

    assert "not a regular file" in str(raised.value)


def test_discovery_rejects_a_step_file_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable step file is a hard error naming the file."""
    write_step(tmp_path, "01-locked.sh", name="Locked", function="run_locked")

    def deny(_path: Path, *_args: str | None, **_kwargs: str | None) -> str:
        """Stand in for ``Path.read_text`` as an unreadable file."""
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_text", deny)

    with pytest.raises(DiscoveryError, match="01-locked.sh") as raised:
        discover(tmp_path)

    assert "cannot be read" in str(raised.value)


@pytest.mark.parametrize(
    ("mode", "first_line"),
    [(0o644, "# shellcheck shell=bash"), (0o755, "#!/usr/bin/env bash")],
)
def test_discovery_ignores_the_mode_bit_and_the_first_line(
    tmp_path: Path, mode: int, first_line: str
) -> None:
    """The child runs a step as ``bash <file>``, so neither bit nor line decides."""
    path = write_step(tmp_path, "01-mode.sh", name="Mode", function="run_mode")
    path.write_text(
        first_line + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    path.chmod(mode)

    steps = discover(tmp_path)

    assert tuple(step.number for step in steps) == (1,)
    assert function_of(steps[0]) == "run_mode"


def test_discovery_reports_a_missing_checks_directory(tmp_path: Path) -> None:
    """A directory that cannot be listed is one error naming the path."""
    missing = tmp_path / "no-such-directory"

    with pytest.raises(DiscoveryError, match="no-such-directory") as raised:
        discover(missing)

    assert "cannot be read" in str(raised.value)


def test_discovery_ignores_a_name_outside_the_step_pattern(tmp_path: Path) -> None:
    """A numbered shell file without the ``NN-`` prefix is not a step."""
    write_step(tmp_path, "01-step.sh", name="Step", function="run_step")
    (tmp_path / "1-short.sh").write_text("echo short\n", encoding="utf-8")
    (tmp_path / "03-note.md").write_text("note\n", encoding="utf-8")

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


def test_discovery_reads_a_registered_step_that_has_no_file(tmp_path: Path) -> None:
    """A Python step comes from the table, so its number needs no numbered file."""
    write_step(tmp_path, "03-three.sh", name="Three", function="run_three")

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the ported body; discovery only records it."""
        return 0

    steps = discover(tmp_path, (Registered(number=1, name="Python", run=body),))

    assert tuple(step.number for step in steps) == (1, 3)
    assert steps[0].name == "Python"
    assert steps[0].path is None
    assert steps[0].run is body
    assert steps[1].path is not None


def test_discovery_refuses_a_file_that_claims_a_registered_number(
    tmp_path: Path,
) -> None:
    """A number claimed twice is a hard error, so neither form shadows the other."""
    write_step(tmp_path, "01-one.sh", name="Shell", function="run_shell")

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the ported body."""
        return 0

    with pytest.raises(DiscoveryError, match="01-one.sh") as raised:
        discover(tmp_path, (Registered(number=1, name="Python", run=body),))

    assert "also claimed by the Python step 'Python'" in str(raised.value)


def test_discovery_refuses_a_duplicate_number_in_the_registered_table(
    tmp_path: Path,
) -> None:
    """Two Python steps claiming one number are an error, not a last-wins merge."""

    def first(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the first body."""
        return 0

    def second(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the second body."""
        return 0

    with pytest.raises(DiscoveryError, match="step number 01") as raised:
        discover(
            tmp_path,
            (
                Registered(number=1, name="First", run=first),
                Registered(number=1, name="Second", run=second),
            ),
        )

    assert "also declared by the Python step 'First'" in str(raised.value)


def test_function_of_refuses_a_python_step(tmp_path: Path) -> None:
    """Only a shell step declares a function, and asking anyway is an error."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for the ported body."""
        return 0

    steps = discover(tmp_path, (Registered(number=1, name="Python", run=body),))

    with pytest.raises(ValueError, match="declares no shell function"):
        function_of(steps[0])


def test_a_step_carries_exactly_one_way_to_run(tmp_path: Path) -> None:
    """A record with both a file and a body, or neither, cannot be built."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for a body."""
        return 0

    with pytest.raises(ValueError, match="exactly one of a shell file or a body"):
        Step(number=1, name="Both", path=tmp_path / "01-both.sh", run=body)

    with pytest.raises(ValueError, match="exactly one of a shell file or a body"):
        Step(number=1, name="Neither")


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


def test_discovery_reads_the_declared_mode_and_defaults_to_any(tmp_path: Path) -> None:
    """A six-argument declaration carries its mode; the shorter forms run always."""
    write_step(tmp_path, "01-any.sh", name="Any", function="run_any")
    write_step(tmp_path, "02-full.sh", name="Full", function="run_full", mode="full")
    (tmp_path / "03-short.sh").write_text(
        'register_step "short" "Short" run_short\n', encoding="utf-8"
    )

    modes = {step.number: step.mode for step in discover(tmp_path)}

    assert modes == {1: Mode.ANY, 2: Mode.FULL, 3: Mode.ANY}


def test_discovery_rejects_an_unknown_mode_token(tmp_path: Path) -> None:
    """A mode outside the three the runner honours names the file and the token."""
    (tmp_path / "01-bad-mode.sh").write_text(
        'register_step "bad" "Bad" run_bad posix sometimes none\n', encoding="utf-8"
    )

    with pytest.raises(DiscoveryError, match="01-bad-mode.sh") as raised:
        discover(tmp_path)

    assert "unknown mode token 'sometimes'" in str(raised.value)
    assert "expected any|full|scoped" in str(raised.value)


@pytest.mark.parametrize(
    ("mode", "scoped", "state"),
    (
        (Mode.ANY, True, None),
        (Mode.ANY, False, None),
        (Mode.FULL, True, "not applicable (mode: full)"),
        (Mode.FULL, False, None),
        (Mode.SCOPED, True, None),
        (Mode.SCOPED, False, "not applicable (mode: scoped)"),
    ),
)
def test_a_steps_mode_decides_which_scopes_it_runs_in(
    mode: Mode, scoped: bool, state: str | None
) -> None:
    """``full`` skips a scoped run and ``scoped`` skips a whole-tree one."""

    def body(_context: StepContext, _paths: tuple[str, ...]) -> int:
        """Stand in for a body the mode decision never calls."""
        return 0

    step = Step(number=1, name="Mode", mode=mode, run=body)

    assert skip_state(step, scoped=scoped) == state


def test_a_scope_is_narrowed_by_paths_or_by_the_scoped_flag() -> None:
    """An empty path list is a whole-tree run unless the caller said otherwise."""
    assert scoped_run(False, ()) is False
    assert scoped_run(False, ("AGENTS.md",)) is True
    assert scoped_run(True, ()) is True

"""Tests for step 03: the pytest step runs through uv and reports its output."""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus_test.checks import python_tests, registered
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""The keyword options one recorded child was started with."""
type _Options = dict[str, Mapping[str, str] | Path | str | float | bool | None]


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _found_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the uv lookup succeed without a uv binary on PATH."""
    monkeypatch.setattr(python_tests.shutil, "which", lambda _name: "/stub/uv")


def _context(root: Path, *, quiet: bool = False) -> RunContext:
    """Return the run's context for ``root``."""
    return RunContext(
        number=3,
        label="test[03 Python tests with pytest]",
        repo_root=root,
        wave=root,
        nix_config="test-nix-config",
        quiet=quiet,
        deadline=None,
        nix_files=(),
    )


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Completed:
    """Return a finished child the way ``stream.run`` reports one."""
    return Completed(argv=(), returncode=returncode, stdout=stdout, stderr=stderr)


def _stub_run(
    monkeypatch: pytest.MonkeyPatch, *results: Completed
) -> tuple[list[tuple[str, ...]], list[_Options]]:
    """Replace ``stream.run`` with a recorder that replays ``results`` in order."""
    calls: list[tuple[str, ...]] = []
    options: list[_Options] = []
    queue = list(results)

    def fake_run(
        argv: Sequence[str],
        **recorded: Mapping[str, str] | Path | str | float | bool | None,
    ) -> Completed:
        """Record ``argv``, emit live child lines, then return the prepared result."""
        calls.append(tuple(argv))
        options.append(dict(recorded))
        result = queue.pop(0)
        label = recorded["label"]
        for line in result.stdout.splitlines():
            sys.stdout.write(f"{label}: {line}\n" if line else f"{label}:\n")
        for line in result.stderr.splitlines():
            sys.stderr.write(f"{label}: {line}\n" if line else f"{label}:\n")
        return Completed(
            argv=tuple(argv),
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(stream, "run", fake_run)
    return calls, options


def test_step_03_declares_uv_and_registers_as_step_three() -> None:
    """The pytest step sits at number 3 and declares the tool it starts."""
    step = next(step for step in registered() if step.id == "pytest")

    assert step.number == 3
    assert step.name == "Python tests with pytest"
    assert step.tools == ("uv",)
    assert step.multiplier == 1.0


def test_step_03_runs_pytest_through_uv_without_virtual_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The child is uv run --locked --no-sync pytest and loses only VIRTUAL_ENV."""
    _found_uv(monkeypatch)
    calls, options = _stub_run(monkeypatch, _completed())
    monkeypatch.setenv("VIRTUAL_ENV", "/stale/venv")
    monkeypatch.setenv("NUCLEUS_KEEP", "kept")
    context = _context(tmp_path)

    code = python_tests.run(context, ("ignored",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("uv", "run", "--locked", "--no-sync", "pytest")]
    assert options[0]["cwd"] == tmp_path
    assert options[0]["timeout"] is None
    assert options[0]["check"] is False
    assert options[0]["display"] == stream.Display.LIVE
    assert options[0]["label"] == "test[03 Python tests with pytest]"
    # WHY the cast: the recorder keeps every option value in one union, so name
    # the shape the step's own ``env`` argument carries and check it at runtime.
    environment = cast("Mapping[str, str]", options[0]["env"])
    assert "VIRTUAL_ENV" not in environment
    assert environment["NUCLEUS_KEEP"] == "kept"
    assert environment["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert environment["NIX_CONFIG"] == "test-nix-config"
    assert captured.out == "test[03 Python tests with pytest]: pytest passed.\n"
    assert captured.err == ""


def test_step_03_streams_child_output_and_the_pass_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A passing run prints the child's capture, then the pass message."""
    _found_uv(monkeypatch)
    _stub_run(monkeypatch, _completed(0, stdout="1 passed\n", stderr="warning\n"))

    code = python_tests.run(_context(tmp_path), ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "test[03 Python tests with pytest]: 1 passed\ntest[03 Python tests with pytest]: pytest passed.\n"
    )
    assert captured.err == "test[03 Python tests with pytest]: warning\n"


def test_step_03_keeps_live_child_output_when_quiet(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A quiet run never suppresses child output or the pass message."""
    _found_uv(monkeypatch)
    _stub_run(monkeypatch, _completed(0, stdout="1 passed\n"))

    code = python_tests.run(_context(tmp_path, quiet=True), ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "test[03 Python tests with pytest]: 1 passed\ntest[03 Python tests with pytest]: pytest passed.\n"
    )
    assert captured.err == ""


def test_step_03_streams_child_output_and_returns_the_failure_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing run always prints its capture and returns the child's code."""
    _found_uv(monkeypatch)
    _stub_run(
        monkeypatch, _completed(2, stdout="FAILED one\n", stderr="AssertionError\n")
    )

    code = python_tests.run(_context(tmp_path, quiet=True), ())

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == "test[03 Python tests with pytest]: FAILED one\n"
    assert captured.err == (
        "test[03 Python tests with pytest]: AssertionError\n"
        "test[03 Python tests with pytest]: error: pytest failed with exit code 2\n"
    )


def test_step_03_reports_a_missing_uv_without_starting_a_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No uv on PATH fails the step and spawns nothing."""
    monkeypatch.setattr(python_tests.shutil, "which", lambda _name: None)
    calls, _options = _stub_run(monkeypatch)

    code = python_tests.run(_context(tmp_path), ())

    captured = capsys.readouterr()
    assert code == 1
    assert calls == []
    assert captured.out == ""
    assert captured.err == (
        "test[03 Python tests with pytest]: error: uv is required but was not found in PATH\n"
    )

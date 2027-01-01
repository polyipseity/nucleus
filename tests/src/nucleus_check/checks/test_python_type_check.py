"""Tests for step 06: ty type checking through uv over the scoped or whole tree."""

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import stream
from nucleus_check.checks import python_type_check
from tests.src.nucleus_check.checks._steps import completed, make_context, stub_run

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
    monkeypatch.setattr(python_type_check.shutil, "which", lambda _name: "/stub/uv")


def test_step_06_reports_a_missing_uv_without_starting_a_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No uv on PATH fails the step and spawns nothing."""
    monkeypatch.setattr(python_type_check.shutil, "which", lambda _name: None)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=6, has_args=True)

    code = python_type_check.run(context, ("src/app.py",))

    captured = capsys.readouterr()
    assert code == 1
    assert calls == []
    assert captured.out == ""
    assert captured.err == (
        "check[06 Python type check with ty]: error: uv is required but was not found in PATH\n"
    )


def test_step_06_skips_a_scoped_run_with_no_python_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no Python file spawns no child and says so."""
    _found_uv(monkeypatch)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=6, has_args=True)

    code = python_type_check.run(context, ("README.md", "src/flake.nix"))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert captured.out == (
        "check[06 Python type check with ty]: 0 Python files in scope — ty check not run.\n"
    )
    assert captured.err == ""


def test_step_06_passes_scoped_python_files_in_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The scoped run keeps caller order, removes VIRTUAL_ENV, and keeps the rest."""
    _found_uv(monkeypatch)
    options: list[_Options] = []
    calls = stub_run(monkeypatch, completed(), options=options)
    context = make_context(tmp_path, number=6, has_args=True, nix_config="run-config")
    monkeypatch.setenv("VIRTUAL_ENV", "/stale/venv")
    monkeypatch.setenv("NUCLEUS_KEEP", "kept")

    code = python_type_check.run(context, ("z.py", "README.md", "a.pyi", "m.py"))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [
        (
            "uv",
            "run",
            "--locked",
            "--no-sync",
            "ty",
            "check",
            "z.py",
            "a.pyi",
            "m.py",
        )
    ]
    assert options[0]["cwd"] == tmp_path
    assert options[0]["timeout"] is None
    assert options[0]["check"] is False
    assert options[0]["display"] == stream.Display.LIVE
    assert options[0]["label"] == "check[06 Python type check with ty]"
    # WHY the cast: the recorder keeps every option value in one union, so name
    # the shape the step's own ``env`` argument carries and check it at runtime.
    environment = cast("Mapping[str, str]", options[0]["env"])
    assert "VIRTUAL_ENV" not in environment
    assert environment["NUCLEUS_KEEP"] == "kept"
    assert environment["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert environment["NIX_CONFIG"] == "run-config"
    assert captured.out == "check[06 Python type check with ty]: ty check passed.\n"
    assert captured.err == ""


def test_step_06_runs_ty_over_the_whole_tree_without_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A whole-tree run passes no path arguments, even when the caller supplied one."""
    _found_uv(monkeypatch)
    calls = stub_run(monkeypatch, completed())
    context = make_context(tmp_path, number=6)

    code = python_type_check.run(context, ("ignored.py",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("uv", "run", "--locked", "--no-sync", "ty", "check")]
    assert captured.out == "check[06 Python type check with ty]: ty check passed.\n"


def test_step_06_streams_a_failing_run_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing ty streams its output, then an error line, and returns its code."""
    _found_uv(monkeypatch)
    calls = stub_run(
        monkeypatch,
        completed(1, stdout="error[invalid-assignment]\n", stderr="ty: failed\n"),
    )
    context = make_context(tmp_path, number=6)

    code = python_type_check.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert calls == [("uv", "run", "--locked", "--no-sync", "ty", "check")]
    assert (
        captured.out
        == "check[06 Python type check with ty]: error[invalid-assignment]\n"
    )
    assert captured.err == (
        "check[06 Python type check with ty]: ty: failed\n"
        "check[06 Python type check with ty]: error: ty check failed with exit code 1\n"
    )

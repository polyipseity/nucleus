"""Tests for step 04: ruff lint through uv over the scoped or whole tree."""

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import stream
from nucleus_check.checks import python_lint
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
    monkeypatch.setattr(python_lint.shutil, "which", lambda _name: "/stub/uv")


def test_step_04_reports_a_missing_uv_without_starting_a_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No uv on PATH fails the step and spawns nothing."""
    monkeypatch.setattr(python_lint.shutil, "which", lambda _name: None)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=4, has_args=True)

    code = python_lint.run(context, ("src/app.py",))

    captured = capsys.readouterr()
    assert code == 1
    assert calls == []
    assert captured.out == ""
    assert captured.err == (
        "check[04 Python lint with ruff]: error: uv is required but was not found in PATH\n"
    )


def test_step_04_skips_a_scoped_run_with_no_python_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A scoped run with no Python file spawns no child and says so."""
    _found_uv(monkeypatch)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=4, has_args=True)

    code = python_lint.run(context, ("README.md", "src/flake.nix"))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert captured.out == (
        "check[04 Python lint with ruff]: 0 Python files in scope — ruff not run.\n"
    )
    assert captured.err == ""


def test_step_04_passes_scoped_python_files_in_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The scoped run keeps caller order, removes VIRTUAL_ENV, and keeps the rest."""
    _found_uv(monkeypatch)
    options: list[_Options] = []
    calls = stub_run(monkeypatch, completed(), options=options)
    context = make_context(tmp_path, number=4, has_args=True, nix_config="run-config")
    monkeypatch.setenv("VIRTUAL_ENV", "/stale/venv")
    monkeypatch.setenv("NUCLEUS_KEEP", "kept")

    code = python_lint.run(context, ("z.py", "README.md", "a.pyi", "m.py"))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [
        (
            "uv",
            "run",
            "--locked",
            "--no-sync",
            "ruff",
            "check",
            "--fix",
            "z.py",
            "a.pyi",
            "m.py",
        )
    ]
    assert options[0]["cwd"] == tmp_path
    assert options[0]["timeout"] is None
    assert options[0]["check"] is False
    assert options[0]["display"] == stream.Display.LIVE
    assert options[0]["label"] == "check[04 Python lint with ruff]"
    # WHY the cast: the recorder keeps every option value in one union, so name
    # the shape the step's own ``env`` argument carries and check it at runtime.
    environment = cast("Mapping[str, str]", options[0]["env"])
    assert "VIRTUAL_ENV" not in environment
    assert environment["NUCLEUS_KEEP"] == "kept"
    assert environment["NUCLEUS_REPO_ROOT"] == str(tmp_path)
    assert environment["NIX_CONFIG"] == "run-config"
    assert captured.out == "check[04 Python lint with ruff]: ruff check passed.\n"
    assert captured.err == ""


def test_step_04_runs_ruff_over_the_whole_tree_without_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A whole-tree run passes no path arguments, even when the caller supplied one."""
    _found_uv(monkeypatch)
    calls = stub_run(monkeypatch, completed())
    context = make_context(tmp_path, number=4)

    code = python_lint.run(context, ("ignored.py",))

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("uv", "run", "--locked", "--no-sync", "ruff", "check", "--fix")]
    assert captured.out == "check[04 Python lint with ruff]: ruff check passed.\n"


def test_step_04_streams_a_failing_run_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing ruff streams its output, then an error line, and returns its code."""
    _found_uv(monkeypatch)
    calls = stub_run(
        monkeypatch,
        completed(2, stdout="one.py:1:1: E501\n", stderr="ruff: failed\n"),
    )
    context = make_context(tmp_path, number=4)

    code = python_lint.run(context, ())

    captured = capsys.readouterr()
    assert code == 2
    assert calls == [("uv", "run", "--locked", "--no-sync", "ruff", "check", "--fix")]
    assert captured.out == "check[04 Python lint with ruff]: one.py:1:1: E501\n"
    assert captured.err == (
        "check[04 Python lint with ruff]: ruff: failed\n"
        "check[04 Python lint with ruff]: error: ruff check failed with exit code 2\n"
    )

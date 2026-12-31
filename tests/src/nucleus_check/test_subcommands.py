"""Tests for the standalone ``packer`` and ``sh`` subcommand bodies."""

from pathlib import Path

import pytest

from nucleus_check import subcommands
from tests.src.nucleus_check.checks._steps import completed, stub_run

"""Public API of this test module (empty)."""
__all__ = ()


def _run_dir(tmp_path: Path) -> Path:
    """Create the run directory the subcommand's context points at."""
    directory = tmp_path / "run"
    directory.mkdir()
    return directory


def test_shell_lints_every_tracked_script(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With no paths ``sh`` lists the tracked ``*.sh`` files and lints those."""
    calls = stub_run(monkeypatch, completed(stdout="a.sh\nb.sh\n"))
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        subcommands.code_formatting,
        "run_shell",
        lambda _context, files: seen.append(files) or 0,
    )

    code = subcommands.shell(tmp_path, _run_dir(tmp_path), (), scoped=False, timeout=5)

    captured = capsys.readouterr()
    assert code == 0
    assert calls == [("git", "-C", str(tmp_path), "ls-files", "*.sh")]
    assert seen == [("a.sh", "b.sh")]
    assert captured.err == ""


def test_shell_lints_the_named_scripts_without_listing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Named paths are the scope, so no git child starts."""
    calls = stub_run(monkeypatch)
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        subcommands.code_formatting,
        "run_shell",
        lambda _context, files: seen.append(files) or 0,
    )

    code = subcommands.shell(
        tmp_path, _run_dir(tmp_path), ("a.sh",), scoped=True, timeout=5
    )

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert seen == [("a.sh",)]
    assert captured.err == ""


def test_shell_scoped_with_no_paths_checks_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty scope is reported rather than widened to the whole tree."""
    calls = stub_run(monkeypatch)
    monkeypatch.setattr(
        subcommands.code_formatting,
        "run_shell",
        lambda _context, _files: pytest.fail("run_shell must not start"),
    )

    code = subcommands.shell(tmp_path, _run_dir(tmp_path), (), scoped=True, timeout=5)

    captured = capsys.readouterr()
    assert code == 0
    assert calls == []
    assert "no shell scripts to check in scoped mode." in captured.out


def test_shell_reports_a_git_failure_and_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A listing that cannot run fails the subcommand instead of passing empty."""
    stub_run(monkeypatch, completed(128, stderr="fatal: not a git repository\n"))
    monkeypatch.setattr(
        subcommands.code_formatting,
        "run_shell",
        lambda _context, _files: pytest.fail("run_shell must not start"),
    )

    code = subcommands.shell(tmp_path, _run_dir(tmp_path), (), scoped=False, timeout=5)

    captured = capsys.readouterr()
    assert code == 1
    assert "cannot list the tracked shell files" in captured.err

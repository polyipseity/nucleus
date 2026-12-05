"""Tests for step 01: the two guard rules, the pin, and the evaluation pass."""

import os
from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus_test.checks import nix_tests
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""A file that forces its assertions the way the repository does."""
_FORCING = """\
builtins.seq (builtins.deepSeq allTests null) {
  success = true;
  testCount = builtins.length allTests;
}
"""

"""A file whose ``builtins.deepSeq`` is a partial application, so nothing is forced."""
_DISCARDED = """\
builtins.seq (builtins.deepSeq allTests) {
  success = true;
}
"""

"""A file that only counts its assertions."""
_COUNTED = """\
{
  success = true;
  testCount = builtins.length allTests;
}
"""


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Completed:
    """Return a finished child the way ``process.run`` reports one."""
    return Completed(argv=(), returncode=returncode, stdout=stdout, stderr=stderr)


def _context(root: Path, files: tuple[str, ...]) -> RunContext:
    """Return the run's context for a tree holding ``files``."""
    return RunContext(
        number=1,
        step_id="nix-tests",
        repo_root=root,
        wave=root,
        nix_config="",
        has_args=False,
        quiet=False,
        deadline=None,
        nix_files=files,
    )


def _write(root: Path, name: str, text: str) -> str:
    """Write one file under ``root`` and return its path relative to it."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return name


@pytest.fixture(autouse=True)
def _pinned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Pin nixpkgs to a stub directory so no test builds the flake input."""
    pinned = tmp_path / "pinned" / "nixpkgs"
    pinned.mkdir(parents=True)
    monkeypatch.setenv("NUCLEUS_PINNED_NIXPKGS", str(pinned))


def test_a_forcing_file_passes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A file that forces its assertions is evaluated and the step passes."""
    seen: list[tuple[str, ...]] = []

    def fake_call(
        _context: RunContext, argv: tuple[str, ...], **_options: object
    ) -> Completed:
        """Record the child and answer as a passing evaluation does."""
        seen.append(argv)
        return _completed()

    monkeypatch.setattr(nix_tests, "call", fake_call)
    name = _write(tmp_path, "tests/modules/one-tests.nix", _FORCING)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 0
    assert seen == [("nix-instantiate", "--eval", "--strict", name)]


def test_a_partial_deep_seq_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A one-argument ``builtins.deepSeq`` never forces the tests."""
    monkeypatch.setattr(
        nix_tests, "call", lambda *_args, **_options: pytest.fail("evaluated anyway")
    )
    name = _write(tmp_path, "tests/modules/one-tests.nix", _DISCARDED)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 1

    captured = capsys.readouterr()
    assert "builtins.seq (builtins.deepSeq allTests) {" in captured.err
    assert "Force evaluation of every test file" in captured.err


def test_a_counted_file_without_forcing_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Counting assertions without forcing them silently skips every one."""
    monkeypatch.setattr(
        nix_tests, "call", lambda *_args, **_options: pytest.fail("evaluated anyway")
    )
    name = _write(tmp_path, "tests/modules/one-tests.nix", _COUNTED)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 1
    assert "only counted via builtins.length but never forced" in (
        capsys.readouterr().err
    )


def test_a_failed_evaluation_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An evaluation that exits non-zero fails the step and names the file."""
    monkeypatch.setattr(
        nix_tests,
        "call",
        lambda *_args, **_options: _completed(returncode=1, stderr="boom\n"),
    )
    name = _write(tmp_path, "tests/modules/one-tests.nix", _FORCING)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 1

    captured = capsys.readouterr()
    assert f"FAIL: {name}" in captured.err
    assert "test: error: FAILED Nix tests:" in captured.err
    assert f"{name}\n" in captured.out
    assert "boom" in captured.out


def test_a_quiet_run_reports_only_the_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--quiet`` drops the per-file ``Testing`` and ``PASS`` lines."""
    monkeypatch.setattr(nix_tests, "call", lambda *_args, **_options: _completed())
    name = _write(tmp_path, "tests/modules/one-tests.nix", _FORCING)
    quiet = _context(tmp_path, (name,))
    context = RunContext(
        number=quiet.number,
        step_id=quiet.step_id,
        repo_root=quiet.repo_root,
        wave=quiet.wave,
        nix_config=quiet.nix_config,
        has_args=quiet.has_args,
        quiet=True,
        deadline=quiet.deadline,
        nix_files=quiet.nix_files,
    )

    assert nix_tests.run(context, ()) == 0

    out = capsys.readouterr().out
    assert "Testing:" not in out
    assert "PASS:" not in out
    assert "all Nix tests passed." in out


def test_an_unbuildable_pin_names_the_derivation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flake input that cannot be built fails before any file is evaluated."""
    monkeypatch.delenv("NUCLEUS_PINNED_NIXPKGS", raising=False)
    monkeypatch.setattr(
        nix_tests,
        "call",
        lambda *_args, **_options: _completed(returncode=1, stderr="403\n"),
    )
    name = _write(tmp_path, "tests/modules/one-tests.nix", _FORCING)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 1

    captured = capsys.readouterr()
    assert "cannot pin <nixpkgs>" in captured.err
    assert "NUCLEUS_PINNED_NIXPKGS" in captured.err
    assert "NIX_PATH" not in os.environ.get("NIX_PATH", "nixpkgs=")


def test_a_built_pin_rewrites_nix_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The built output's ``nixpkgs`` directory becomes ``<nixpkgs>``."""
    monkeypatch.delenv("NUCLEUS_PINNED_NIXPKGS", raising=False)
    monkeypatch.delenv("NIX_PATH", raising=False)
    inputs = tmp_path / "inputs"
    (inputs / "nixpkgs").mkdir(parents=True)
    calls: list[tuple[str, ...]] = []

    def fake_call(
        _context: RunContext, argv: tuple[str, ...], **_options: object
    ) -> Completed:
        """Answer the pin build with the input directory, and pass the evaluation."""
        calls.append(argv)
        if argv[:2] == ("nix", "build"):
            return _completed(stdout=f"{inputs}\n")
        return _completed()

    monkeypatch.setattr(nix_tests, "call", fake_call)
    name = _write(tmp_path, "tests/modules/one-tests.nix", _FORCING)

    assert nix_tests.run(_context(tmp_path, (name,)), ()) == 0

    assert calls[0][:2] == ("nix", "build")
    assert os.environ["NIX_PATH"] == f"nixpkgs={inputs}/nixpkgs"
    assert os.environ["NUCLEUS_PINNED_NIXPKGS"] == f"{inputs}/nixpkgs"

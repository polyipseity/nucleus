"""Tests for the in-process prek hook installer."""

from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_apply import prek
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def test_a_checkout_without_prek_toml_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repository that did not opt in never runs ``prek``."""
    calls: list[tuple[str, ...]] = []

    def _record(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Record the argv a caller would have run."""
        calls.append(argv)
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(prek.process, "run", _record)
    prek.install_hooks(tmp_path)
    assert calls == []


def test_a_missing_prek_warns_and_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An opted-in checkout without ``prek`` warns rather than failing the apply."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: None)
    prek.install_hooks(tmp_path)
    captured = capsys.readouterr()
    assert "prek binary not found" in captured.err
    assert str(tmp_path) in captured.err


def test_a_failing_prek_install_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that opted in must not lose its hooks silently."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: "/usr/bin/prek")

    def _fail(argv: tuple[str, ...], **_: object) -> process.Completed:
        """Answer the status a failing ``prek install`` reports."""
        return process.Completed(argv=argv, returncode=3, stdout="", stderr="")

    monkeypatch.setattr(prek.process, "run", _fail)
    with pytest.raises(ApplyError):
        prek.install_hooks(tmp_path)
    assert "failed to install hooks" in capsys.readouterr().err


def test_the_install_runs_in_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``prek install --quiet`` runs with the checkout as its working directory."""
    (tmp_path / "prek.toml").write_text("")
    monkeypatch.setattr(prek.shutil, "which", lambda _name: "/usr/bin/prek")
    seen: list[tuple[tuple[str, ...], Path | None]] = []

    def _record(argv: tuple[str, ...], **kwargs: object) -> process.Completed:
        """Record the argv and working directory one run would use."""
        cwd = kwargs.get("cwd")
        seen.append((argv, cwd if isinstance(cwd, Path) else None))
        return process.Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(prek.process, "run", _record)
    prek.install_hooks(tmp_path)
    assert seen == [(("/usr/bin/prek", "install", "--quiet"), tmp_path)]

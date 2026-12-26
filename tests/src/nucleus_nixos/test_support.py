"""Parity tests for the NixOS activation support's repo-root resolver."""

import sys
from pathlib import Path

import pytest

from nucleus.core import repo, stream
from nucleus_nixos import _support

"""Public API of this test module (empty)."""
__all__ = ()

"""A Nix store path is POSIX, matching the core resolver's own guard."""
_posix = pytest.mark.skipif(sys.platform == "win32", reason="a Nix store path is POSIX")


def _checkout(root: Path) -> Path:
    """Create the minimum checkout the resolver accepts and return it."""
    (root / "src").mkdir(parents=True)
    (root / "src" / "flake.nix").write_text("{}", encoding="utf-8")
    return root


def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep resolution off the real checkout, SYSTEM file, and git working tree."""
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(tmp_path / "absent"))
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setattr(
        _support,
        "__file__",
        str(tmp_path / "absent" / "src" / "nucleus_nixos" / "_support.py"),
    )
    monkeypatch.setattr(repo, "_git_root", lambda: None)


def _resolved(value: Path | None) -> Path:
    """Require a resolved checkout and return its physical path."""
    assert value is not None
    return value.resolve()


def test_repo_root_accepts_the_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NUCLEUS_REPO_ROOT`` names the checkout and is resolved."""
    _isolate(monkeypatch, tmp_path)
    root = _checkout(tmp_path / "nucleus")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(root))

    assert _resolved(_support.repo_root()) == root.resolve()


def test_repo_root_reads_the_system_repo_root_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SYSTEM repo-root file names the checkout when the env is unset."""
    _isolate(monkeypatch, tmp_path)
    root = _checkout(tmp_path / "nucleus")
    record = tmp_path / "repo-root"
    record.write_text(f"{root}\n", encoding="utf-8")
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(record))

    assert _resolved(_support.repo_root()) == root.resolve()


def test_repo_root_falls_back_to_the_git_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A checkout discovered by git resolves after the env and system file miss."""
    root = _checkout(tmp_path / "nucleus")
    stream.run(
        ("git", "init", "-q", str(root)),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=True,
    )
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(tmp_path / "absent"))
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setattr(
        _support,
        "__file__",
        str(tmp_path / "absent" / "src" / "nucleus_nixos" / "_support.py"),
    )
    monkeypatch.chdir(root)

    assert _resolved(_support.repo_root()) == root.resolve()


def test_repo_root_walks_up_from_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The package ancestor walk finds a checkout without env or git."""
    _isolate(monkeypatch, tmp_path)
    root = _checkout(tmp_path / "nucleus")
    package = root / "src" / "nucleus_nixos"
    package.mkdir()
    monkeypatch.setattr(_support, "__file__", str(package / "_support.py"))

    assert _resolved(_support.repo_root()) == root.resolve()


@_posix
def test_repo_root_ignores_a_store_env_override_and_uses_the_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store snapshot in the env is warned about and the system file wins."""
    _isolate(monkeypatch, tmp_path)
    root = _checkout(tmp_path / "nucleus")
    record = tmp_path / "repo-root"
    record.write_text(f"{root}\n", encoding="utf-8")
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", "/nix/store/snapshot")
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(record))

    assert _resolved(_support.repo_root()) == root.resolve()
    assert "Nix store path" in capsys.readouterr().err


@_posix
def test_repo_root_rejects_a_store_system_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A store snapshot in the SYSTEM file is warned about and never returned."""
    _isolate(monkeypatch, tmp_path)
    record = tmp_path / "repo-root"
    record.write_text("/nix/store/snapshot\n", encoding="utf-8")
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(record))

    assert _support.repo_root() is None

    captured = capsys.readouterr()
    assert "repo-root: error:" in captured.err
    assert "Nix store path" in captured.err
    assert "cannot determine the nucleus repository root" in captured.err


def test_repo_root_reports_when_no_checkout_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No configured checkout reports the single resolver's error line."""
    _isolate(monkeypatch, tmp_path)

    assert _support.repo_root() is None
    assert "repo-root: error: cannot determine the nucleus repository root" in (
        capsys.readouterr().err
    )

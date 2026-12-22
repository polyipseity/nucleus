"""Behavioural tests for `nucleus.core.repo`: checkout resolution for scripts and packages.

`script_repository_root` answers what `nucleus utils shell repo-root` prints, and
`repository_root` locates the checkout from the installed package. Every case
here pins one arm of their order: `NUCLEUS_REPO_ROOT`, the SYSTEM repo-root
file, the walk above the script or package, and the refusal of a Nix store
snapshot in the first two.
"""

import sys
from pathlib import Path

import pytest

from nucleus.core import repo

"""Public API of this test module (empty)."""
__all__ = ()

"""A store path no case accepts: the GC'd snapshot Nix evaluation would yield."""
_STORE = "/nix/store/nonexistent-source"

"""The store arm of the refusal is POSIX, because only a POSIX host has a store.

WHY: ``_in_store`` matches the ``/nix/store`` anchor of a Nix store path, and
Windows has neither Nix nor that anchor, so the arm cannot fire there.
"""
_posix = pytest.mark.skipif(sys.platform == "win32", reason="a Nix store path is POSIX")


def _checkout(root: Path) -> Path:
    """Make ``root`` a checkout and return it: `src/flake.nix` is the marker."""
    (root / "src").mkdir(parents=True)
    (root / "src" / "flake.nix").write_text("", encoding="utf-8")
    return root


def _record(path: Path, value: str) -> Path:
    """Write ``value`` as the SYSTEM repo-root file at ``path`` and return it."""
    path.write_text(f"{value}\n", encoding="utf-8")
    return path


def _no_record(path: Path) -> Path:
    """Return a repo-root file path that holds nothing, which is the absent case."""
    return path / "absent"


@_posix
def test_a_store_override_falls_through_to_the_recorded_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store snapshot in the environment is refused, and the system file decides."""
    live = _checkout(tmp_path / "live")
    record = _record(tmp_path / "system-repo-root", str(live))
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", _STORE)
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(record))
    recorded: list[str] = []

    assert repo.script_repository_root(None, warn=recorded.append) == live
    assert len(recorded) == 1
    assert _STORE in recorded[0]


@_posix
def test_a_store_override_falls_through_to_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no record, the walk above the script finds the checkout a store path hid."""
    live = _checkout(tmp_path / "live")
    script_dir = live / "src" / "nucleus_utils" / "shell"
    script_dir.mkdir(parents=True)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", _STORE)
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(_no_record(tmp_path)))
    recorded: list[str] = []

    assert (
        repo.script_repository_root(script_dir, warn=recorded.append) == live.resolve()
    )


def test_an_ordinary_override_is_accepted_and_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live path wins outright, and it is resolved before it is returned."""
    live = _checkout(tmp_path / "live")
    link = tmp_path / "link"
    link.symlink_to(live)
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(link))
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(_no_record(tmp_path)))
    recorded: list[str] = []

    assert repo.script_repository_root(None, warn=recorded.append) == live.resolve()
    assert recorded == []


@_posix
def test_a_recorded_store_path_is_refused_and_the_walk_takes_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A system file that records a snapshot is reported, then the walk decides."""
    live = _checkout(tmp_path / "live")
    script_dir = live / "src" / "nucleus_utils" / "shell"
    script_dir.mkdir(parents=True)
    record = _record(tmp_path / "system-repo-root", f"{_STORE}-fake")
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(record))
    recorded: list[str] = []

    assert (
        repo.script_repository_root(script_dir, warn=recorded.append) == live.resolve()
    )
    assert len(recorded) == 1
    assert "Nix store path" in recorded[0]


@pytest.fixture(name="unrecorded")
def fixture_unrecorded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Hide both the caller's override and the system record, then return a checkout."""
    monkeypatch.delenv("NUCLEUS_REPO_ROOT", raising=False)
    monkeypatch.setenv(repo.REPO_ROOT_FILE_ENV, str(tmp_path / "absent-repo-root"))
    checkout = tmp_path / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "src" / "flake.nix").write_text("{}", encoding="utf-8")
    return checkout


def test_the_package_ancestors_reach_a_source_checkout(
    unrecorded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editable checkout resolves with neither an override nor a record.

    The module sits at ``src/nucleus/core/repo.py``, so the walk climbs three
    parents. Two stop at ``src``, which is no checkout, and the resolver then
    refuses to run anywhere.
    """
    monkeypatch.setattr(
        repo, "__file__", str(unrecorded / "src" / "nucleus" / "core" / "repo.py")
    )
    assert repo.repository_root() == unrecorded

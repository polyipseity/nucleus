"""Tests for the stale Nix build symlinks."""

import pathlib

import pytest

from nucleus_windows import nix_artifact

"""Public API of this module."""
__all__: tuple[str, ...] = ()


def test_no_alias_answers_nothing(tmp_path: pathlib.Path) -> None:
    """A root holding no alias has nothing stale."""
    assert nix_artifact.stale(tmp_path) == ()


def test_both_patterns_are_found(tmp_path: pathlib.Path) -> None:
    """`result` and every `result-*` are both aliases."""
    (tmp_path / "result").symlink_to(tmp_path / "store-a")
    (tmp_path / "result-drv").symlink_to(tmp_path / "store-b")
    assert nix_artifact.stale(tmp_path) == (
        tmp_path / "result",
        tmp_path / "result-drv",
    )


def test_a_real_file_is_kept(tmp_path: pathlib.Path) -> None:
    """A regular file named `result` belongs to somebody, so it is not an alias."""
    (tmp_path / "result").write_text("mine")
    assert nix_artifact.stale(tmp_path) == ()
    assert (tmp_path / "result").exists()


def test_a_real_directory_is_kept(tmp_path: pathlib.Path) -> None:
    """A directory named `result` likewise stays."""
    (tmp_path / "result").mkdir()
    assert nix_artifact.stale(tmp_path) == ()


def test_an_unrelated_name_is_ignored(tmp_path: pathlib.Path) -> None:
    """Only the aliases are aliases."""
    (tmp_path / "results").symlink_to(tmp_path / "store-c")
    assert nix_artifact.stale(tmp_path) == ()


def test_clear_removes_the_alias(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clearing removes what is an alias and reports it."""
    (tmp_path / "result").symlink_to(tmp_path / "store-a")
    seen: list[pathlib.Path] = []

    def remove(path: pathlib.Path, *, recursive: bool = False) -> bool:
        """Record the removal and answer that it happened."""
        seen.append(path)
        path.unlink()
        return True

    monkeypatch.setattr(nix_artifact.deletion, "remove", remove)
    assert nix_artifact.clear(tmp_path) == (tmp_path / "result",)
    assert seen == [tmp_path / "result"]
    assert not (tmp_path / "result").exists()


def test_clear_keeps_what_the_transport_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused removal is not reported as removed."""
    (tmp_path / "result").symlink_to(tmp_path / "store-a")
    monkeypatch.setattr(nix_artifact.deletion, "remove", lambda *_a, **_k: False)
    assert nix_artifact.clear(tmp_path) == ()
    assert (tmp_path / "result").is_symlink()

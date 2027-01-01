"""Tests for the decrypted-wallpaper sweep."""

from pathlib import Path

import pytest

from nucleus_gc import wallpapers
from tests.src.nucleus_gc.stub import Recorder

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture
def output_dir(home: Path) -> Path:
    """Create the user's decrypted wallpaper directory."""
    directory = home / "Pictures" / "wallpapers"
    directory.mkdir(parents=True)
    return directory


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    """Create the default overlay the managed wallpaper sources live in."""
    return tmp_path / "src" / "users" / "default" / "wallpapers"


def test_stale_file_is_removed(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """A decrypted file with no encrypted source is a leftover."""
    stale = output_dir / "gone.png"
    stale.write_text("")
    wallpapers.stale(tmp_path)
    assert removal.paths == [stale]


def test_file_with_an_encrypted_source_is_kept(
    output_dir: Path,
    source_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """The managed blob is the authority, so a backed file stays."""
    kept = output_dir / "kept.png"
    kept.write_text("")
    (source_dir / "encrypted").mkdir(parents=True)
    (source_dir / "encrypted" / "kept.png.sops").write_text("")
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_symlink_to_a_live_source_is_kept(
    output_dir: Path,
    source_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """A symlink whose unencrypted source exists is a live link."""
    link = output_dir / "linked.png"
    link.symlink_to("/dev/null")
    (source_dir / "wallpapers").mkdir(parents=True)
    (source_dir / "wallpapers" / "linked.png").write_text("")
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_broken_symlink_is_removed(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """A symlink with no managed source points at nothing worth keeping."""
    link = output_dir / "broken.png"
    link.symlink_to("/nix/store/missing")
    wallpapers.stale(tmp_path)
    assert removal.paths == [link]


def test_automator_xml_and_hidden_entries_are_ignored(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """The AppleScript wrapper and dot files are not wallpapers."""
    (output_dir / "change.xml").write_text("")
    (output_dir / ".hidden.png").write_text("")
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_directory_entry_is_ignored(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
) -> None:
    """Only files and symlinks are wallpapers."""
    (output_dir / "nested").mkdir()
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_user_overlay_wins_over_the_default(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source in the invoking user's overlay keeps the file too."""
    kept = output_dir / "mine.png"
    kept.write_text("")
    monkeypatch.setenv("USER", "admin")
    overlay = tmp_path / "src" / "users" / "admin" / "wallpapers" / "encrypted"
    overlay.mkdir(parents=True)
    (overlay / "mine.png.sops").write_text("")
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_missing_output_directory_is_a_no_op(
    home: Path, tmp_path: Path, removal: Recorder
) -> None:
    """A host without decrypted wallpapers has nothing to sweep."""
    wallpapers.stale(tmp_path)
    assert removal.calls == []


def test_failed_removal_reports_an_error_and_count(
    output_dir: Path,
    tmp_path: Path,
    removal: Recorder,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A leftover that survives reports an error and a failed count."""
    removal.result = False
    stale = output_dir / "gone.png"
    stale.write_text("")
    assert wallpapers.stale(tmp_path) == 1
    captured = capsys.readouterr()
    assert f"gc: error: failed to remove stale wallpaper '{stale}'" in captured.err
    assert "warning:" not in captured.err

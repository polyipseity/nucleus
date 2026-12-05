"""Behavioural tests for `nucleus.core.fs`."""

import os
import sys
from pathlib import Path

import pytest

from nucleus.core import fs

"""Public API of this test module (empty)."""
__all__ = ()

"""POSIX permission bits do not exist on Windows, where ``st_mode`` is synthetic."""
_requires_posix_modes = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits do not exist on Windows"
)


def test_ensure_dir_creates_missing_parents(tmp_path: Path) -> None:
    """A nested path is created down to its final component."""
    target = tmp_path / "a" / "b"
    fs.ensure_dir(target)
    assert target.is_dir()


def test_ensure_dir_accepts_an_existing_directory(tmp_path: Path) -> None:
    """Repeating the call is not an error."""
    fs.ensure_dir(tmp_path)
    assert tmp_path.is_dir()


def test_ensure_dir_rejects_an_existing_file(tmp_path: Path) -> None:
    """A file in the way is reported instead of silently accepted."""
    target = tmp_path / "file"
    target.write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        fs.ensure_dir(target)


def test_write_text_creates_parents_and_round_trips_through_read_text(
    tmp_path: Path,
) -> None:
    """`write_text` and `read_text` agree, and missing parents are created."""
    target = tmp_path / "nested" / "text.txt"
    fs.write_text(target, "h\u00e9llo\n")
    assert target.read_text(encoding="utf-8") == "h\u00e9llo\n"
    assert fs.read_text(target) == "h\u00e9llo\n"


def test_write_text_replaces_existing_contents(tmp_path: Path) -> None:
    """A second write leaves only the new text."""
    target = tmp_path / "text.txt"
    fs.write_text(target, "long contents")
    fs.write_text(target, "short")
    assert fs.read_text(target) == "short"


def test_write_text_atomic_replaces_contents_and_leaves_no_siblings(
    tmp_path: Path,
) -> None:
    """The rename lands on the target and the temporary file is gone."""
    target = tmp_path / "doc.json"
    fs.write_text_atomic(target, "first")
    fs.write_text_atomic(target, "second")
    assert fs.read_text(target) == "second"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["doc.json"]


def test_write_text_atomic_creates_parents(tmp_path: Path) -> None:
    """The atomic writer creates missing parents like the plain writer."""
    target = tmp_path / "a" / "b" / "doc.txt"
    fs.write_text_atomic(target, "text")
    assert fs.read_text(target) == "text"


def test_write_text_atomic_keeps_old_contents_when_the_rename_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed rename leaves the previous file whole and no temporary file behind."""
    target = tmp_path / "doc.txt"
    fs.write_text(target, "old")

    def refuse_replace(source: Path, destination: Path) -> None:
        """Simulate a rename that fails after the temporary file is written."""
        raise OSError("rename refused")

    monkeypatch.setattr(os, "replace", refuse_replace)
    with pytest.raises(OSError, match="rename refused"):
        fs.write_text_atomic(target, "new")

    assert fs.read_text(target) == "old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["doc.txt"]


@_requires_posix_modes
def test_write_text_leaves_mode_0644_under_a_restrictive_umask(tmp_path: Path) -> None:
    """The process umask cannot narrow the mode of a written file."""
    target = tmp_path / "text.txt"
    previous = os.umask(0o077)
    try:
        fs.write_text(target, "text")
    finally:
        os.umask(previous)
    assert target.stat().st_mode & 0o777 == 0o644


@_requires_posix_modes
def test_write_text_widens_an_existing_0600_file(tmp_path: Path) -> None:
    """A file left at 0o600 is writable to the service user that reads it later."""
    target = tmp_path / "text.txt"
    fs.write_text(target, "old")
    target.chmod(0o600)
    fs.write_text(target, "new")
    assert target.stat().st_mode & 0o777 == 0o644


@_requires_posix_modes
def test_write_text_atomic_leaves_mode_0644_under_a_restrictive_umask(
    tmp_path: Path,
) -> None:
    """The temporary file's own 0o600 does not survive onto the target."""
    target = tmp_path / "text.txt"
    previous = os.umask(0o077)
    try:
        fs.write_text_atomic(target, "text")
    finally:
        os.umask(previous)
    assert target.stat().st_mode & 0o777 == 0o644


@_requires_posix_modes
def test_write_text_atomic_widens_an_existing_0600_file(tmp_path: Path) -> None:
    """The rename lands a file the service user can read over one it cannot."""
    target = tmp_path / "text.txt"
    fs.write_text(target, "old")
    target.chmod(0o600)
    fs.write_text_atomic(target, "new")
    assert target.stat().st_mode & 0o777 == 0o644

"""Tests for the bounded bulk deletion transport."""

import os
import shutil
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_gc import deletion

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(argv: tuple[str, ...], status: int = 0) -> process.Completed:
    """Return a finished child with the given argv and status."""
    return process.Completed(argv=argv, returncode=status, stdout="", stderr="")


def _safe_rm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve ``safe-rm`` as the only available deletion transport."""
    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: "/bin/safe-rm" if name == "safe-rm" else None,
    )


def test_remove_entries_removes_many_entries_with_one_tool_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every top-level entry reaches one transport child instead of one each."""
    root = tmp_path / "cache"
    root.mkdir()
    entries = tuple(_directory(root, index) for index in range(5))
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and delete every path after ``--``."""
        calls.append(tuple(argv))
        for word in argv[argv.index("--") + 1 :]:
            target = Path(word)
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        return _completed(tuple(argv))

    _safe_rm(monkeypatch)
    monkeypatch.setattr(deletion.stream, "run", run)
    assert deletion.remove_entries(entries) == 5
    assert len(calls) == 1
    assert calls[0][:4] == ("/bin/safe-rm", "-r", "-f", "--")
    assert calls[0][4:] == tuple(str(entry) for entry in entries)
    assert all(not entry.exists() for entry in entries)


def test_remove_entries_chunks_the_argument_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A list too large for one argument vector splits across bounded calls."""
    entries = tuple(
        _file(tmp_path / f"entry-{'x' * 180}-{index}") for index in range(400)
    )
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Record the call and leave every file in place."""
        calls.append(tuple(argv))
        return _completed(tuple(argv))

    _safe_rm(monkeypatch)
    monkeypatch.setattr(deletion.stream, "run", run)
    assert deletion.remove_entries(entries) == 0
    assert len(calls) > 1
    for argv in calls:
        size = sum(len(os.fsencode(word)) + 1 for word in argv)
        assert size <= deletion._ARG_BUDGET
        assert argv[:4] == ("/bin/safe-rm", "-r", "-f", "--")
    assert [
        Path(word) for argv in calls for word in argv[argv.index("--") + 1 :]
    ] == list(entries)


def test_remove_entries_counts_only_entries_that_left(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A surviving entry is not counted as removed even when the child fails."""
    kept = _file(tmp_path / "kept")
    gone = _file(tmp_path / "gone")

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Delete one path and report a failed child."""
        gone.unlink()
        return _completed(tuple(argv), status=1)

    _safe_rm(monkeypatch)
    monkeypatch.setattr(deletion.stream, "run", run)
    assert deletion.remove_entries((kept, gone)) == 1
    assert kept.exists()
    assert not gone.exists()


def test_remove_entries_with_no_paths_skips_the_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty entry list runs no child at all."""
    monkeypatch.setattr(
        deletion.stream,
        "run",
        lambda *_a, **_k: pytest.fail("no transport call is expected"),
    )
    assert deletion.remove_entries(()) == 0


def _directory(root: Path, index: int) -> Path:
    """Create and return one directory entry under ``root``."""
    path = root / f"entry-{index}"
    path.mkdir()
    return path


def _file(path: Path) -> Path:
    """Create and return one file entry at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path

"""Tests for the graveyard report and the recoverable deletion transport."""

import os
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_gc import console, deletion, graveyard

"""Public API of this test module (empty)."""
__all__ = ()

"""A modification time far enough in the past that the oldest entry is unambiguous."""
_OLDEST = 1_577_836_800

"""A modification time between the other two."""
_MIDDLE = 1_672_531_200

"""A modification time newer than the other two."""
_NEWER = 1_704_067_200

"""The nested payload the recursive byte total has to include, in bytes."""
_NESTED_BYTES = 131_072


def _seed_grave(grave: Path) -> Path:
    """Seed two files and one directory, each with a distinct mtime."""
    nested = grave / "nested"
    nested.mkdir()
    deep = nested / "deep.bin"
    deep.write_bytes(b"x" * _NESTED_BYTES)
    (grave / "newer.txt").write_text("newer\n", encoding="utf-8")
    (grave / "oldest.txt").write_text("oldest\n", encoding="utf-8")
    # Directory mtimes move when a child is created, so the directory is stamped last.
    os.utime(grave / "oldest.txt", (_OLDEST, _OLDEST))
    os.utime(grave / "newer.txt", (_NEWER, _NEWER))
    os.utime(nested, (_MIDDLE, _MIDDLE))
    return deep


def _completed(
    argv: tuple[str, ...], status: int = 0, stdout: str = "", stderr: str = ""
) -> process.Completed:
    """Return a finished child with the given streams and status."""
    return process.Completed(argv=argv, returncode=status, stdout=stdout, stderr=stderr)


def test_graveyard_reports_count_bytes_and_oldest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The report names the newest path, the entry count, and ``du``'s size."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    for name, mtime in (("middle", 200), ("oldest", 100), ("newest", 300)):
        entry = grave / name
        entry.write_text("")
        os.utime(entry, (mtime, mtime))
    monkeypatch.setenv("RIP_GRAVEYARD", str(grave))
    monkeypatch.setattr(
        graveyard.stream,
        "run",
        lambda argv, **_options: _completed(tuple(argv), stdout="12\t/stub\n"),
    )
    graveyard.report()
    assert capsys.readouterr().out.splitlines() == [
        f"GC: graveyard: {grave}",
        "GC: entries: 3",
        "GC: bytes: 12288",
        f"GC: oldest: {grave / 'oldest'}",
    ]


def test_the_graveyard_du_probe_is_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``du`` answer becomes the byte total, so it stays out of the console."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with one kibibyte count."""
        calls.append(dict(options))
        return _completed(tuple(argv), stdout="7\t/stub\n")

    monkeypatch.setattr(graveyard.stream, "run", run)
    assert graveyard._kilobytes(grave) == 7
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_graveyard_absent_is_reported_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent graveyard reports zero entries and no oldest path."""
    missing = tmp_path / "absent"
    monkeypatch.setenv("RIP_GRAVEYARD", str(missing))
    graveyard.report()
    assert capsys.readouterr().out.splitlines() == [
        f"GC: graveyard: {missing}",
        "GC: entries: 0",
        "GC: bytes: 0",
        "GC: oldest: none",
    ]


def test_graveyard_defaults_to_the_user_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the variable the managed USER root supplies the path, still empty."""
    monkeypatch.delenv("RIP_GRAVEYARD", raising=False)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    graveyard.report()
    assert capsys.readouterr().out.splitlines() == [
        f"GC: graveyard: {tmp_path / 'state' / 'rip' / 'graveyard'}",
        "GC: entries: 0",
        "GC: bytes: 0",
        "GC: oldest: none",
    ]


def test_graveyard_report_totals_a_real_tree_and_removes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real ``du`` walk totals the tree recursively, and every entry survives."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    deep = _seed_grave(grave)
    monkeypatch.setenv("RIP_GRAVEYARD", str(grave))
    # WHY the decoy root: a report that echoed NUCLEUS_USER_ROOT instead of reading
    # RIP_GRAVEYARD would name the other path and count nothing under it.
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path / "other-root"))
    graveyard.report()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4
    assert lines[0] == f"GC: graveyard: {grave}"
    assert lines[1] == "GC: entries: 3"
    assert lines[2].startswith("GC: bytes: ")
    # WHY the nested payload: the total has to come from a recursive walk, so a
    # report that sized only the top-level files would fall short of it.
    assert int(lines[2].removeprefix("GC: bytes: ")) >= _NESTED_BYTES
    assert lines[3] == f"GC: oldest: {grave / 'oldest.txt'}"
    assert sorted(entry.name for entry in grave.iterdir()) == [
        "nested",
        "newer.txt",
        "oldest.txt",
    ]
    assert deep.read_bytes() == b"x" * _NESTED_BYTES


def test_graveyard_fallback_counts_the_entries_under_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unset variable reads the entries under ``<USER root>/state/rip/graveyard``."""
    grave = tmp_path / "state" / "rip" / "graveyard"
    grave.mkdir(parents=True)
    _seed_grave(grave)
    monkeypatch.delenv("RIP_GRAVEYARD", raising=False)
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    graveyard.report()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"GC: graveyard: {grave}"
    assert lines[1] == "GC: entries: 3"


def test_graveyard_du_failure_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``du`` that fails is a hard error, not a zero-byte report."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    monkeypatch.setenv("RIP_GRAVEYARD", str(grave))
    monkeypatch.setattr(
        graveyard.stream,
        "run",
        lambda argv, **_options: _completed(
            tuple(argv), status=1, stderr="du: denied\n"
        ),
    )
    with pytest.raises(console.GcError):
        graveyard.report()


def test_du_output_without_a_number_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unparseable ``du`` output refuses instead of reading as zero."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    monkeypatch.setenv("RIP_GRAVEYARD", str(grave))
    monkeypatch.setattr(
        graveyard.stream,
        "run",
        lambda argv, **_options: _completed(tuple(argv), stdout="not a number\n"),
    )
    with pytest.raises(console.GcError):
        graveyard.report()


@pytest.mark.parametrize(
    ("recursive", "flags"), ((False, ("-f",)), (True, ("-r", "-f")))
)
def test_safe_rm_is_preferred(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recursive: bool,
    flags: tuple[str, ...],
) -> None:
    """A host with both transports uses ``safe-rm`` with ``rm``'s own flags."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: f"/bin/{name}",
    )
    monkeypatch.setattr(
        deletion.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    target = tmp_path / "entry"
    assert deletion.remove(target, recursive=recursive) is True
    assert calls == [("/bin/safe-rm", *flags, "--", str(target))]


def test_rip_is_the_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``safe-rm`` the burial goes through ``rip``."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        deletion.shutil,
        "which",
        lambda name: "/bin/rip" if name == "rip" else None,
    )
    monkeypatch.setattr(
        deletion.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    target = tmp_path / "entry"
    assert deletion.remove(target, recursive=True) is True
    assert calls == [("/bin/rip", "-f", "--", str(target))]


def test_no_transport_refuses_to_delete(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without either transport reports the gap instead of calling ``rm``."""
    monkeypatch.setattr(deletion.shutil, "which", lambda _name: None)
    with pytest.raises(console.GcError):
        deletion.remove(Path("/nonexistent"))
    assert "no recoverable deletion tool is available" in capsys.readouterr().err


def test_failed_removal_uses_the_live_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused removal streams the transport live and reports its failure."""
    monkeypatch.setattr(deletion.shutil, "which", lambda name: f"/bin/{name}")
    recorded: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Return the failed transport result and record its stream options."""
        recorded.append((tuple(argv), options))
        return _completed(tuple(argv), status=1, stderr="denied\n")

    monkeypatch.setattr(deletion.stream, "run", run)
    assert deletion.remove(tmp_path / "entry") is False
    assert recorded[0][0] == ("/bin/safe-rm", "-f", "--", str(tmp_path / "entry"))
    assert recorded[0][1]["display"] == stream.Display.LIVE
    assert recorded[0][1]["label"] == "GC"

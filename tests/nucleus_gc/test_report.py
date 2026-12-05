"""Tests for the graveyard report and the recoverable deletion transport."""

import os
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_gc import console, deletion, graveyard

"""Public API of this test module (empty)."""
__all__ = ()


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
        graveyard.process,
        "run",
        lambda argv, **_options: _completed(tuple(argv), stdout="12\t/stub\n"),
    )
    graveyard.report()
    assert capsys.readouterr().out.splitlines() == [
        f"gc: graveyard: {grave}",
        "gc: entries: 3",
        "gc: bytes: 12288",
        f"gc: oldest: {grave / 'oldest'}",
    ]


def test_graveyard_absent_is_reported_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent graveyard reports zero entries and no oldest path."""
    missing = tmp_path / "absent"
    monkeypatch.setenv("RIP_GRAVEYARD", str(missing))
    graveyard.report()
    assert capsys.readouterr().out.splitlines() == [
        f"gc: graveyard: {missing}",
        "gc: entries: 0",
        "gc: bytes: 0",
        "gc: oldest: none",
    ]


def test_graveyard_defaults_to_the_user_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the variable the managed USER root supplies the path."""
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(tmp_path))
    graveyard.report()
    assert (
        f"graveyard: {tmp_path / 'state' / 'rip' / 'graveyard'}"
        in capsys.readouterr().out
    )


def test_graveyard_du_failure_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``du`` that fails is a hard error, not a zero-byte report."""
    grave = tmp_path / "graveyard"
    grave.mkdir()
    monkeypatch.setenv("RIP_GRAVEYARD", str(grave))
    monkeypatch.setattr(
        graveyard.process,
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
        graveyard.process,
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
        deletion.process,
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
        deletion.process,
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


def test_failed_removal_writes_the_transport_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused removal keeps the transport's own reason on stderr."""
    monkeypatch.setattr(deletion.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        deletion.process,
        "run",
        lambda argv, **_options: _completed(tuple(argv), status=1, stderr="denied\n"),
    )
    assert deletion.remove(tmp_path / "entry") is False
    assert capsys.readouterr().err == "denied\n"

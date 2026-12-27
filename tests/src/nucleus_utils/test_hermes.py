"""Behaviour of ``hermes-backup`` and ``hermes-restore``."""

import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest

from nucleus.core import process
from nucleus_utils import hermes
from tests.src.nucleus_utils.support import (
    invoke_hermes_restore,
    invoke_utils,
    point_home,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _record(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture the argv the backup hands hermes, with a zero exit status."""
    seen: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the backup instead of spawning the CLI."""
        del _options
        seen.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(hermes.stream, "run", fake_run)
    return seen


def test_a_full_backup_names_a_timestamped_archive_and_keeps_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The archive lands under the data tree with the upstream retention."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    monkeypatch.setattr(hermes, "_now", lambda: datetime(2026, 1, 2, 3, 4, 5))
    seen = _record(monkeypatch)

    assert invoke_utils(hermes, ("full",)) == 0

    archive = (
        tmp_path
        / "data"
        / "hermes-agent"
        / "backups"
        / "hermes-backup-full-20260102-030405.zip"
    )
    assert seen == [("/bin/hermes", "backup", "-o", str(archive), "-k", "3")]


def test_a_quick_backup_leaves_retention_to_upstream(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A quick snapshot takes no output path and no retention flag."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    seen = _record(monkeypatch)

    assert invoke_utils(hermes, ("quick",)) == 0

    assert seen == [("/bin/hermes", "backup", "--quick")]


def test_another_mode_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown mode prints the usage to stderr and exits 2."""
    assert invoke_utils(hermes, ("partial",)) == 2
    assert "must be one of: full, quick" in capsys.readouterr().err


def test_a_missing_cli_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A PATH without hermes must not traceback."""
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: None)

    assert invoke_utils(hermes, ("full",)) == 1
    assert "hermes is not on PATH" in capsys.readouterr().err


def _profile(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Point the home at ``root`` and leave ``HERMES_HOME`` unset, as a bare host has it."""
    point_home(monkeypatch, root)
    monkeypatch.delenv("HERMES_HOME", raising=False)


def _archive(root: Path, stamp: str, *, state: datetime | None = None) -> Path:
    """Write one full archive, and the live state.db when ``state`` is given.

    WHY the archive's mtime comes from its stamp: the restore orders archives by
    mtime, ``glob`` returns directory order, and that order differs between
    filesystems, so two archives left at one mtime let either one win the sort.
    """
    backup_dir = root / "data" / "hermes-agent" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    archive = backup_dir / f"hermes-backup-full-{stamp}.zip"
    archive.write_text("archive\n")
    written = datetime.strptime(stamp, "%Y%m%d-%H%M%S").timestamp()
    os.utime(archive, (written, written))
    if state is not None:
        (root / ".hermes").mkdir(exist_ok=True)
        database = root / ".hermes" / "state.db"
        database.write_text("state\n")
        os.utime(database, (state.timestamp(), state.timestamp()))
    return archive


def _import(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture the argv the restore hands hermes, with a zero exit status."""
    seen: list[tuple[str, ...]] = []

    def fake_run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the import instead of spawning the CLI."""
        del _options
        seen.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(hermes.stream, "run", fake_run)
    return seen


def test_restore_imports_the_newest_archive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The newest full archive is the one handed to hermes."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    _archive(tmp_path, "20260101-000000")
    newest = _archive(tmp_path, "20260102-000000")
    seen = _import(monkeypatch)
    assert invoke_hermes_restore(()) == 0
    assert seen == [("/bin/hermes", "import", str(newest), "--force")]


def test_restore_refuses_to_overwrite_newer_live_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A newer state.db wins over the archive unless the caller insists."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    _archive(tmp_path, "20260101-000000", state=datetime(2026, 1, 3))
    seen = _import(monkeypatch)
    assert invoke_hermes_restore(()) == 1
    assert "live state.db is newer" in capsys.readouterr().err
    assert seen == []


def test_force_imports_anyway(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The guard is the caller's to override."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    newest = _archive(tmp_path, "20260101-000000", state=datetime(2026, 1, 3))
    seen = _import(monkeypatch)
    assert invoke_hermes_restore(("--force",)) == 0
    assert seen == [("/bin/hermes", "import", str(newest), "--force")]


def test_restore_reports_an_empty_backup_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No archive is a hard error, and the path is named."""
    _profile(monkeypatch, tmp_path)
    assert invoke_hermes_restore(()) == 1
    assert "no full archive in" in capsys.readouterr().err


def test_restore_reports_a_missing_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive without the CLI cannot be imported."""
    _profile(monkeypatch, tmp_path)
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: None)
    _archive(tmp_path, "20260101-000000")
    assert invoke_hermes_restore(()) == 1
    assert "hermes is not on PATH" in capsys.readouterr().err


def test_restore_rejects_another_argument(capsys: pytest.CaptureFixture[str]) -> None:
    """An unknown argument prints the usage to stderr and exits 2."""
    assert invoke_hermes_restore(("--hard",)) == 2
    assert "usage: nucleus utils hermes-restore [options]" in capsys.readouterr().err

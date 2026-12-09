"""Behaviour of ``hermes-backup``: the archive it names and the argv it hands on."""

from datetime import datetime

import pytest

from nucleus_utils import hermes

"""Public API of this test module (empty)."""
__all__ = ()


def _record(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Capture the argv the command asks to replace itself with."""
    seen: list[tuple[str, ...]] = []
    monkeypatch.setattr(hermes, "_replace", lambda argv: seen.append(argv) or 0)
    return seen


def test_a_full_backup_names_a_timestamped_archive_and_keeps_three(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The archive lands under the data tree with the upstream retention."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    monkeypatch.setattr(hermes, "_now", lambda: datetime(2026, 1, 2, 3, 4, 5))
    seen = _record(monkeypatch)

    assert hermes.run(("full",)) == 0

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
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: "/bin/hermes")
    seen = _record(monkeypatch)

    assert hermes.run(("quick",)) == 0

    assert seen == [("/bin/hermes", "backup", "--quick")]


def test_another_mode_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """The shell printed the usage to stderr and exited 2."""
    assert hermes.run(("partial",)) == 2
    assert "usage: hermes-backup {full|quick}" in capsys.readouterr().err


def test_a_missing_cli_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A PATH without hermes must not traceback."""
    monkeypatch.setattr(hermes.shutil, "which", lambda _name: None)

    assert hermes.run(("full",)) == 1
    assert "hermes is not on PATH" in capsys.readouterr().err

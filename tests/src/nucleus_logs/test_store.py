"""Tests for log identities and the archive ordering they rely on."""

from pathlib import Path

import pytest

from nucleus_logs import console, store

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.parametrize(
    "name",
    ("app.1", "app.12x", "app.1.x", "v2.0", "app.0", "a/b", "app 1", "app\t"),
)
def test_archive_shaped_names_are_refused(name: str) -> None:
    """A name carrying a dot and a digit, or leaving the character set, is refused."""
    with pytest.raises(console.LogsError, match="invalid log name"):
        store.validate_name(name)


@pytest.mark.parametrize("name", ("app", "v2", "app.x1", "a.b-c_d"))
def test_plain_names_are_accepted(name: str) -> None:
    """Names without an archive marker stay valid."""
    store.validate_name(name)


def test_list_names_skips_archives_and_a_missing_root(tmp_path: Path) -> None:
    """Only live logs are identities, and a missing root holds none."""
    (tmp_path / "app.log").write_text("")
    (tmp_path / "app.1.log").write_text("")
    (tmp_path / "app.1.log.gz").write_text("")
    (tmp_path / "notes.txt").write_text("")
    assert store.list_names(tmp_path) == ("app",)
    assert store.list_names(tmp_path / "missing") == ()


def test_append_flags_request_binary_mode_when_platform_offers_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows append opens stay binary so newline bytes remain LF."""
    monkeypatch.setattr(store.os, "O_BINARY", 0x8000, raising=False)
    assert store._append_flags() & 0x8000


def test_archive_paths_order_newest_first(tmp_path: Path) -> None:
    """``.1`` is the newest archive, so it comes last in the oldest-first order."""
    for name in ("app.10.log", "app.2.log", "app.1.log.gz", "app.log"):
        (tmp_path / name).write_text("")
    ordered = [path.name for path in store.archive_paths(tmp_path, "app")]
    assert ordered == ["app.10.log", "app.2.log", "app.1.log.gz"]


def test_archive_paths_ignore_another_logs_history(tmp_path: Path) -> None:
    """A name that merely starts with the log's name is not its archive."""
    (tmp_path / "app2.1.log").write_text("")
    assert store.archive_paths(tmp_path, "app") == ()

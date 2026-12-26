"""Behaviour of the ``/usr/local/bin`` symlink farm.

The summary reports the farm's state rather than its write count, and a link
whose text matches but whose store path is gone is reported as dangling. The
farm directory comes from the environment, so no test touches the real
``/usr/local/bin``.
"""

import os
from pathlib import Path

import pytest

from nucleus_macos import _support, symlink_farm

"""Public API of this test module (empty)."""
__all__ = ()

"""A store path that cannot exist, which is the shape a GC leaves behind."""
_GONE = "/nix/store/00000000000000000000000000000000-nucleus-test-gone/bin/gone"


def farm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Point the farm at a temporary directory and return it with its log."""
    directory = tmp_path / "farm"
    monkeypatch.setenv(symlink_farm.FARM_DIR_ENV, str(directory))
    return directory, tmp_path / "symlink-farm.log"


def target(tmp_path: Path, name: str = "tool") -> str:
    """Return a real file the farm can link to."""
    path = tmp_path / "store" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("", encoding="utf-8")
    return str(path)


def test_a_fresh_farm_creates_every_link_and_counts_them_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The count is the farm's state, not the number of writes."""
    directory, log = farm(tmp_path, monkeypatch)
    first = target(tmp_path, "one")
    second = target(tmp_path, "two")
    assert symlink_farm.run((f"{first}->one {second}->two", str(log))) == 0
    assert (directory / "one").is_symlink()
    assert (directory / "two").is_symlink()
    assert "2 active symlinks" in capsys.readouterr().out


def test_a_converged_farm_reports_links_as_active_not_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second run writes nothing and still reports both links."""
    _directory, log = farm(tmp_path, monkeypatch)
    first = target(tmp_path, "one")
    second = target(tmp_path, "two")
    entry = f"{first}->one {second}->two"
    assert symlink_farm.run((entry, str(log))) == 0
    capsys.readouterr()
    assert symlink_farm.run((entry, str(log))) == 0
    assert "2 active symlinks" in capsys.readouterr().out


def test_a_changed_target_is_relinked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mapping that moved converges to the new target."""
    directory, log = farm(tmp_path, monkeypatch)
    first = target(tmp_path, "one")
    second = target(tmp_path, "two")
    assert symlink_farm.run((f"{first}->tool", str(log))) == 0
    assert symlink_farm.run((f"{second}->tool", str(log))) == 0
    # WHY ``samefile`` and not the link text: Windows stores an absolute target
    # behind a ``\\?\`` prefix, so the text a link reads back is not the text a
    # caller wrote. The claim is that the link reaches the new file.
    assert os.path.samefile(directory / "tool", second)


def test_an_unlisted_store_link_is_reaped_and_a_foreign_link_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sweep covers store links only."""
    directory, log = farm(tmp_path, monkeypatch)
    keep = target(tmp_path, "keep")
    assert symlink_farm.run((f"{keep}->keep {_GONE}->stale", str(log))) == 0
    (directory / "foreign").symlink_to("/usr/local/some-tool")
    capsys.readouterr()
    assert symlink_farm.run((f"{keep}->keep", str(log))) == 0
    assert not (directory / "stale").is_symlink()
    assert (directory / "foreign").is_symlink()
    assert "1 GC'd" in capsys.readouterr().out


def test_a_dangling_link_is_reported_and_not_counted_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """String equality alone cannot see that the store path is gone."""
    directory, log = farm(tmp_path, monkeypatch)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tool").symlink_to(_GONE)
    assert symlink_farm.run((f"{_GONE}->tool", str(log))) == 0
    captured = capsys.readouterr()
    assert "1 dangling" in captured.out
    assert "1 active symlinks" not in captured.out
    assert "does not exist" in captured.err


def test_the_marker_file_is_never_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The marker is not a link, so the sweep must leave it alone."""
    directory, log = farm(tmp_path, monkeypatch)
    keep = target(tmp_path, "keep")
    assert symlink_farm.run((f"{keep}->keep", str(log))) == 0
    (directory / symlink_farm.MARKER).touch()
    capsys.readouterr()
    assert symlink_farm.run((f"{keep}->keep", str(log))) == 0
    assert (directory / symlink_farm.MARKER).is_file()
    assert "0 GC'd" in capsys.readouterr().out


def test_a_regular_file_at_a_farm_name_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale file at a managed name would otherwise block the symlink."""
    directory, log = farm(tmp_path, monkeypatch)
    directory.mkdir(parents=True)
    (directory / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
    assert symlink_farm.run((f"{target(tmp_path)}->tool", str(log))) == 0
    assert (directory / "tool").is_symlink()


def test_an_unmanaged_regular_file_survives_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file the farm does not manage is not the farm's to remove."""
    directory, log = farm(tmp_path, monkeypatch)
    directory.mkdir(parents=True)
    (directory / "unmanaged").write_text("#!/bin/sh\n", encoding="utf-8")
    assert symlink_farm.run((f"{target(tmp_path)}->tool", str(log))) == 0
    assert (directory / "unmanaged").is_file()


def test_no_arguments_prints_the_hidden_route_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The step usage names the hidden apply route."""
    status = _support.entry(lambda _argv: symlink_farm.run(()), ())
    assert status == 1
    assert (
        "usage: nucleus apply internal macos symlink_farm '<target->name> ...' [log]"
        in capsys.readouterr().err
    )


def test_a_malformed_entry_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A word without a separator would otherwise converge a nonsense name."""
    _directory, log = farm(tmp_path, monkeypatch)
    status = _support.entry(
        lambda _argv: symlink_farm.run(("/nix/store/x->", str(log))), ()
    )
    assert status == 1
    assert "malformed farm entry" in capsys.readouterr().err


def test_the_verbose_environment_variable_does_not_duplicate_announcements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The removed NUCLEUS_VERBOSE switch no longer echoes changed links twice."""
    directory, log = farm(tmp_path, monkeypatch)
    monkeypatch.setenv("NUCLEUS_VERBOSE", "1")
    link = target(tmp_path, "tool")
    assert symlink_farm.run((f"{link}->tool", str(log))) == 0
    out = capsys.readouterr().out
    assert out.count(f"symlink-farm: tool → {link}\n") == 1
    assert (directory / "tool").is_symlink()


def test_symlink_farm_reports_each_changed_link_and_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each changed link and each swept removal is announced before the summary."""
    directory, log = farm(tmp_path, monkeypatch)
    keep = target(tmp_path, "keep")
    assert symlink_farm.run((f"{keep}->keep {_GONE}->stale", str(log))) == 0
    assert f"symlink-farm: keep → {keep}\n" in capsys.readouterr().out
    assert symlink_farm.run((f"{keep}->keep", str(log))) == 0
    out = capsys.readouterr().out
    assert f"symlink-farm: GC removed stale → {_GONE}\n" in out
    assert "1 GC'd" in out
    assert not (directory / "stale").is_symlink()

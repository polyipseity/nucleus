"""The Windows mount-table limb of :func:`nucleus_cloud.mounts.state`."""

import sys
from collections.abc import Generator
from pathlib import Path
from typing import override

import pytest

from nucleus.core import process, stream
from nucleus_cloud import mounts

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer as the Windows host does, on any test machine."""
    monkeypatch.setattr(sys, "platform", "win32")


def test_windows_state_needs_the_mount_point_to_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """A missing directory is the ``absent:`` verdict and needs no listing."""
    _windows(monkeypatch)
    assert mounts.state(str(tmp_path / "gone")) == "absent:not-listed"
    assert not runner.calls


def test_windows_state_reads_a_populated_directory_as_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """One entry proves the reparse points resolve, so the mount is live."""
    _windows(monkeypatch)
    point = tmp_path / "clouds" / "iCloud"
    point.mkdir(parents=True)
    (point / "Documents").mkdir()
    assert mounts.state(str(point)) == "present"
    assert not runner.calls


def test_windows_state_reads_an_empty_directory_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """An unmounted rclone directory exists but lists nothing."""
    _windows(monkeypatch)
    point = tmp_path / "clouds" / "iCloud"
    point.mkdir(parents=True)
    assert mounts.state(str(point)) == "absent:empty"
    assert not runner.calls


def test_windows_state_reads_an_unreadable_directory_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """An unreadable mount point counts as down, not as undeterminable."""

    class Unreadable(Path):
        """A directory whose listing fails the way an offline drive does."""

        @override
        def iterdir(self) -> Generator[Unreadable]:
            """Fail the listing with the OS error an offline drive raises."""
            raise OSError("drive is offline")

    _windows(monkeypatch)
    monkeypatch.setattr(mounts, "Path", Unreadable)
    assert mounts.state(str(tmp_path)) == "absent:empty"
    assert not runner.calls


def test_posix_state_still_reads_the_mount_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """The POSIX limb is unchanged: the table names the mount point."""
    monkeypatch.setattr(sys, "platform", "linux")
    runner.rule(("mount",), out=f"{tmp_path} on {tmp_path} (fuse)\n")
    assert mounts.state(str(tmp_path)) == "present"
    assert runner.ran("mount")


def test_a_timed_out_probe_stays_undeterminable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: Runner
) -> None:
    """The bound and its verdict survive the limb split."""

    def timeout(argv: object, **options: object) -> process.Completed:
        """Raise the bound's own error instead of reading the table."""
        raise TimeoutError

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(stream, "run", timeout)
    assert mounts.state(str(tmp_path)) == "unknown:probe-bound"

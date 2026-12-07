"""Tests for the WinGet lockfile merge."""

import pathlib

import pytest

from nucleus_windows import winget_dsc

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The two-package DSC file every test starts from."""
_CONFIG = """\
properties:
  configurationVersion: 0.2.0
  resources:
    - resource: Microsoft.WinGet.Client/Package
      settings:
        id: Anysphere.Cursor
        source: winget
    - resource: Microsoft.WinGet.Client/Package
      settings:
        id: OBSProject.OBSStudio.Pre-release
        source: winget
"""


def _check(
    tmp_path: pathlib.Path,
    lockfile: str | None = '{"winget": {"Anysphere.Cursor": "1.2.3"}}',
    enabled: tuple[str, ...] | None = None,
) -> list[str]:
    """Return the emitted lines for one config, lockfile, and filter."""
    config = tmp_path / "packages.dsc.yml"
    config.write_text(_CONFIG)
    lock = tmp_path / "lockfile.json"
    if lockfile is not None:
        lock.write_text(lockfile)
    output = tmp_path / "out.yml"
    winget_dsc.convert(config, lock, output, enabled)
    return output.read_text().splitlines()


def test_a_pin_is_injected_after_its_source(tmp_path: pathlib.Path) -> None:
    """The pinned package gets a version line, the unpinned one does not."""
    lines = _check(tmp_path)
    assert "        version: 1.2.3" in lines
    pinned = lines.index("        version: 1.2.3")
    assert lines[pinned - 1] == "        source: winget"
    assert lines.count("        version: 1.2.3") == 1


def test_a_missing_lockfile_copies_the_config(tmp_path: pathlib.Path) -> None:
    """An unpinned Config still converges, so this is a warning not a failure."""
    lines = _check(tmp_path, lockfile=None)
    assert lines == _CONFIG.splitlines()


def test_an_unreadable_lockfile_copies_the_config(tmp_path: pathlib.Path) -> None:
    """A lockfile that does not parse is treated like a missing one."""
    assert _check(tmp_path, lockfile="{ not json") == _CONFIG.splitlines()


def test_an_absent_winget_section_copies_the_config(tmp_path: pathlib.Path) -> None:
    """A lockfile without WinGet pins leaves every resource alone."""
    assert _check(tmp_path, lockfile='{"nix": {}}') == _CONFIG.splitlines()


def test_the_filter_drops_a_disabled_package(tmp_path: pathlib.Path) -> None:
    """Only the enabled package survives the filter."""
    lines = _check(tmp_path, enabled=("Anysphere.Cursor",))
    assert any("Anysphere.Cursor" in line for line in lines)
    assert not any("OBSProject" in line for line in lines)


def test_an_empty_filter_drops_every_package(tmp_path: pathlib.Path) -> None:
    """An empty enable set keeps nothing, which is what the overlap flag means."""
    lines = _check(tmp_path, enabled=())
    assert not any("resource:" in line for line in lines)


def test_no_filter_keeps_every_package(tmp_path: pathlib.Path) -> None:
    """`None` is unset, so nothing is dropped."""
    lines = _check(tmp_path, enabled=None)
    assert sum("resource:" in line for line in lines) == 2


def test_a_missing_config_is_an_error(tmp_path: pathlib.Path) -> None:
    """There is nothing to merge into, and that is reported."""
    with pytest.raises(FileNotFoundError, match="source DSC not found at"):
        winget_dsc.convert(
            tmp_path / "absent.yml", tmp_path / "lock.json", tmp_path / "out.yml"
        )


def test_lines_outside_a_resource_are_verbatim(tmp_path: pathlib.Path) -> None:
    """The header and the resources key survive untouched."""
    lines = _check(tmp_path)
    assert lines[:3] == ["properties:", "  configurationVersion: 0.2.0", "  resources:"]

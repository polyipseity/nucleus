"""Tests for the WinGet lockfile merge into DSC v3 documents."""

import pathlib

import pytest

from nucleus.dsc import document
from nucleus_windows import winget_dsc

"""Public API of this module."""
__all__: tuple[str, ...] = ()

"""The two-package DSC v3 document every test starts from."""
_CONFIG = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: cursor
    type: Microsoft.WinGet/Package
    properties:
      id: Anysphere.Cursor
      source: winget
  - name: obsStudio
    type: Microsoft.WinGet/Package
    properties:
      id: OBSProject.OBSStudio.Pre-release
      source: winget
"""

"""A DSC v3 document mixing package, native, and nested adapter resources."""
_MIXED = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: cursor
    type: Microsoft.WinGet/Package
    properties:
      id: Anysphere.Cursor
      source: winget
  - name: wallpaperPath
    type: Microsoft.Windows/Registry
    properties:
      keyPath: HKCU\\Control Panel\\Desktop
      valueName: Wallpaper
      valueData:
        String: bg.png
  - name: legacy
    type: Microsoft.Windows/WindowsPowerShell
    properties:
      resources:
        - name: nested
          type: PSDscResources/Script
          properties:
            id: Anysphere.Cursor
            source: winget
"""

"""A package resource whose source line precedes its id."""
_SOURCE_BEFORE_ID = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: cursor
    type: Microsoft.WinGet/Package
    properties:
      source: winget
      id: Anysphere.Cursor
"""

"""The repository root, two directories above this test module."""
_ROOT = pathlib.Path(__file__).resolve().parents[2]

"""The shipped v3 fixture the converter is exercised against."""
_FIXTURE = (
    _ROOT
    / "tests"
    / "fixtures"
    / "windows-dsc"
    / "convert-from-winget-lockfile-to-dsc.dsc.yml"
)


def _check(
    tmp_path: pathlib.Path,
    lockfile: str | None = '{"winget": {"Anysphere.Cursor": "1.2.3"}}',
    enabled: tuple[str, ...] | None = None,
    config_text: str | None = None,
    config_path: pathlib.Path | None = None,
) -> list[str]:
    """Return the emitted lines for one config, lockfile, and filter."""
    config = config_path
    if config is None:
        config = tmp_path / "packages.dsc.yml"
        config.write_text(_CONFIG if config_text is None else config_text)
    lock = tmp_path / "lockfile.json"
    if lockfile is not None:
        lock.write_text(lockfile)
    output = tmp_path / "out.yml"
    winget_dsc.convert(config, lock, output, enabled)
    return output.read_text().splitlines()


def test_a_pin_is_injected_after_its_source(tmp_path: pathlib.Path) -> None:
    """The pinned package gets a version line, the unpinned one does not."""
    lines = _check(tmp_path)
    assert "      version: 1.2.3" in lines
    pinned = lines.index("      version: 1.2.3")
    assert lines[pinned - 1] == "      source: winget"
    assert lines.count("      version: 1.2.3") == 1


def test_the_converted_document_satisfies_the_v3_loader(tmp_path: pathlib.Path) -> None:
    """The injected document still parses as a DSC v3 configuration document."""
    _check(tmp_path)
    loaded = document.load(tmp_path / "out.yml")
    assert [resource.name for resource in loaded.resources] == ["cursor", "obsStudio"]


def test_a_nested_adapter_resource_is_untouched(tmp_path: pathlib.Path) -> None:
    """Nested adapter properties neither receive a pin nor get filtered."""
    lines = _check(tmp_path, config_text=_MIXED, enabled=("Anysphere.Cursor",))
    assert "            id: Anysphere.Cursor" in lines
    assert "            source: winget" in lines
    legacy = lines.index("  - name: legacy")
    assert all("version:" not in line for line in lines[legacy:])
    assert "  - name: wallpaperPath" in lines
    assert "  - name: legacy" in lines


def test_a_source_before_id_package_is_still_pinned(tmp_path: pathlib.Path) -> None:
    """The package pin does not depend on id appearing before source."""
    lines = _check(tmp_path, config_text=_SOURCE_BEFORE_ID)
    source = lines.index("      source: winget")
    assert lines[source + 1] == "      version: 1.2.3"
    loaded = document.load(tmp_path / "out.yml")
    assert [resource.name for resource in loaded.resources] == ["cursor"]


def test_an_unpinned_package_id_is_reported(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package id absent from the lockfile warns with the id it could not pin."""
    lines = _check(tmp_path)
    assert "      version: 1.2.3" in lines
    error = capsys.readouterr().err
    assert "OBSProject.OBSStudio.Pre-release" in error
    assert "no lockfile pin" in error


def test_a_missing_lockfile_copies_the_config(tmp_path: pathlib.Path) -> None:
    """An unpinned document still converges, so this is a warning not a failure."""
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
    assert not any("Microsoft.WinGet/Package" in line for line in lines)


def test_no_filter_keeps_every_package(tmp_path: pathlib.Path) -> None:
    """`None` is unset, so nothing is dropped."""
    lines = _check(tmp_path, enabled=None)
    assert sum("Microsoft.WinGet/Package" in line for line in lines) == 2


def test_a_missing_config_is_an_error(tmp_path: pathlib.Path) -> None:
    """There is nothing to merge into, and that is reported."""
    with pytest.raises(FileNotFoundError, match="source DSC not found at"):
        winget_dsc.convert(
            tmp_path / "absent.yml", tmp_path / "lock.json", tmp_path / "out.yml"
        )


def test_lines_outside_a_resource_are_verbatim(tmp_path: pathlib.Path) -> None:
    """The header and the resources key survive untouched."""
    lines = _check(tmp_path)
    assert lines[:2] == [
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json",
        "resources:",
    ]


def test_the_shipped_fixture_converts_as_v3(tmp_path: pathlib.Path) -> None:
    """The fixture converts, filters, pins, and loads as a v3 document."""
    lines = _check(
        tmp_path,
        lockfile='{"winget": {"Example.Enabled": "1.0.0"}}',
        enabled=("Example.Enabled",),
        config_path=_FIXTURE,
    )
    assert "      version: 1.0.0" in lines
    assert any("scoop-install-marker" in line for line in lines)
    loaded = document.load(tmp_path / "out.yml")
    assert [resource.name for resource in loaded.resources] == [
        "enabledPackage",
        "ScoopInstall",
        "FontAwesomeInstall",
    ]

"""Windows managed Python 3.14 parity across provisioning sources."""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root, from this file's location."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""The WinGet package id that provisions the managed Python 3.14."""
_PYTHON_PACKAGE = "Python.Python.3.14"

"""The Windows DSC document that installs system packages."""
_PACKAGES_DSC = (
    _REPO_ROOT / "src" / "nucleus_windows" / "host" / "system" / "packages.dsc.yml"
)

"""The generated Windows WinGet allow-list read by apply."""
_WINGET_PACKAGES = (
    _REPO_ROOT / "src" / "nucleus_windows" / "host" / "system" / "winget-packages.json"
)

"""The shared package registry that maps tools to carriers."""
_CORE_DEFAULT_NIX = _REPO_ROOT / "src" / "nucleus" / "core" / "default.nix"

"""The lockfile that pins every managed WinGet package version."""
_LOCKFILE = _REPO_ROOT / "src" / "lockfiles" / "lockfile.json"

"""The shared PowerShell profile template whose Windows shim names Python."""
_PROFILE = _REPO_ROOT / "src" / "nucleus_utils" / "shell" / "profile.ps1.in"


def test_dsc_installs_the_managed_python_3_14() -> None:
    """The Windows package baseline provisions Python 3.14, not 3.13."""
    text = _PACKAGES_DSC.read_text(encoding="utf-8")
    assert "  - name: ensurePython314IsInstalled\n" in text
    assert f"      id: {_PYTHON_PACKAGE}\n" in text
    assert "Python 3.14" in text
    assert "Python313" not in text
    assert "Python 3.13" not in text
    assert "Python.Python.3.13" not in text


def test_registry_maps_python_to_the_3_14_winget_package() -> None:
    """The shared managed package registry detects the 3.14 WinGet id."""
    text = _CORE_DEFAULT_NIX.read_text(encoding="utf-8")
    match = re.search(
        r"^    python = \{.*?^\s*winget = \"([^\"]+)\";",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match is not None
    assert match.group(1) == _PYTHON_PACKAGE


def test_lockfile_pins_the_python_3_14_winget_version() -> None:
    """The lockfile carries a 3.14 patch version for the 3.14 WinGet id.

    WHY the shape and not a fixed patch: the lockfile is the source of truth and
    a routine ``nucleus update winget`` moves it, so a hardcoded patch would fail
    a test that the update left correct.
    """
    lockfile = cast(
        "Mapping[str, JSON]",
        jsonio.read(_LOCKFILE),
    )
    section = cast("Mapping[str, JSON]", lockfile["winget"])
    pin = section.get(_PYTHON_PACKAGE)
    assert isinstance(pin, str)
    assert re.fullmatch(r"3\.14\.[0-9]+", pin) is not None
    assert "Python.Python.3.13" not in section


def test_generated_winget_enable_list_carries_python_3_14() -> None:
    """The generated WinGet allow-list names the 3.14 package and no 3.13 one."""
    document = cast("Mapping[str, JSON]", jsonio.read(_WINGET_PACKAGES))
    packages = cast("list[JSON]", document["packages"])
    assert _PYTHON_PACKAGE in packages
    assert "Python.Python.3.13" not in packages


def test_profile_python_shim_points_at_the_managed_python_3_14() -> None:
    """The Windows python shim resolves the WinGet 3.14 install directory."""
    text = _PROFILE.read_text(encoding="utf-8")
    assert r"Programs\Python\Python314\python.exe" in text
    assert r"Python\Python313" not in text

"""Pin how the shared registry answers host, platform, and flag questions."""

import json
from pathlib import Path

import pytest

from nucleus_windows import platform_registry

"""Public API of this test module (empty)."""
__all__ = ()


def _registry(tmp_path: Path) -> Path:
    """Write the smallest registry the queries can answer from."""
    path = tmp_path / "host-platform-registry.json"
    path.write_text(
        json.dumps(
            {
                "hosts": {
                    "MacBook": {"platform": "macOS"},
                    "Windows": {"platform": "Windows"},
                },
                "platforms": {
                    "macOS": {"flags": {"darwin": True, "posix": True}},
                    "Windows": {"flags": {"win32": True}},
                    "Bare": {},
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_the_override_wins_when_it_names_something() -> None:
    """An explicit host is the caller's decision, not a default's."""
    assert platform_registry.host_key({"NUCLEUS_HOST": "NixOS"}) == "NixOS"


@pytest.mark.parametrize("override", ["", "   "])
def test_a_blank_override_falls_back(override: str) -> None:
    """A half-set variable must not rename the host."""
    assert platform_registry.host_key({"NUCLEUS_HOST": override}) == "Windows"


def test_an_absent_override_falls_back() -> None:
    """With nothing set the host is Windows, as the PowerShell module answered."""
    assert platform_registry.host_key({}) == "Windows"


def test_a_host_maps_to_its_platform(tmp_path: Path) -> None:
    """The mapping lives in the registry, never in the code."""
    registry = _registry(tmp_path)
    assert platform_registry.platform_for_host(registry, "MacBook") == "macOS"


def test_an_unknown_host_is_an_error(tmp_path: Path) -> None:
    """Applying another host's policy would be worse than stopping."""
    with pytest.raises(platform_registry.RegistryError, match="NixOS"):
        platform_registry.platform_for_host(_registry(tmp_path), "NixOS")


def test_a_flag_reads_its_platform_entry(tmp_path: Path) -> None:
    """The flag is looked up on the mapped platform, not the host."""
    registry = _registry(tmp_path)
    assert platform_registry.platform_flag(registry, "MacBook", "darwin") is True
    assert platform_registry.platform_flag(registry, "Windows", "win32") is True


def test_an_unset_flag_is_false_not_an_error(tmp_path: Path) -> None:
    """Callers ask about optional capabilities, so absence is an answer."""
    registry = _registry(tmp_path)
    assert platform_registry.platform_flag(registry, "MacBook", "win32") is False


def test_a_platform_without_flags_is_false(tmp_path: Path) -> None:
    """A platform entry carrying no flags map answers false for every flag."""
    path = tmp_path / "host-platform-registry.json"
    path.write_text(
        json.dumps(
            {
                "hosts": {"Odd": {"platform": "Bare"}},
                "platforms": {"Bare": {}},
            }
        ),
        encoding="utf-8",
    )
    assert platform_registry.platform_flag(path, "Odd", "posix") is False


def test_a_missing_platform_is_an_error(tmp_path: Path) -> None:
    """A host naming a platform the registry never defines cannot be answered."""
    path = tmp_path / "host-platform-registry.json"
    path.write_text(
        json.dumps({"hosts": {"Odd": {"platform": "Ghost"}}, "platforms": {}}),
        encoding="utf-8",
    )
    with pytest.raises(platform_registry.RegistryError, match="Ghost"):
        platform_registry.platform_flag(path, "Odd", "posix")


def test_a_host_without_a_platform_is_an_error(tmp_path: Path) -> None:
    """An entry that names no platform cannot be mapped to one."""
    path = tmp_path / "host-platform-registry.json"
    path.write_text(
        json.dumps({"hosts": {"Odd": {}}, "platforms": {}}), encoding="utf-8"
    )
    with pytest.raises(platform_registry.RegistryError, match="carries no platform"):
        platform_registry.platform_for_host(path, "Odd")

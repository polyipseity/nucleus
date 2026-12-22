"""Behavioural tests for `nucleus.core.platform_`."""

import sys

import pytest

from nucleus.core.platform_ import Host, current_host, host_name

"""Public API of this test module (empty)."""
__all__ = ()


def test_host_values_match_the_registry_keys() -> None:
    """The three values are the platform keys of `host-platform-registry.json`."""
    assert {host.value for host in Host} == {"macOS", "NixOS", "Windows"}


def test_host_members_compare_as_their_registry_key() -> None:
    """A `Host` is usable as the registry key without a conversion step."""
    assert Host.LINUX == "NixOS"


@pytest.mark.parametrize(
    ("platform_value", "expected"),
    [
        ("darwin", Host.MACOS),
        ("linux", Host.LINUX),
        ("win32", Host.WINDOWS),
    ],
)
def test_current_host_maps_sys_platform(
    monkeypatch: pytest.MonkeyPatch,
    platform_value: str,
    expected: Host,
) -> None:
    """Each supported `sys.platform` value selects its host."""
    monkeypatch.setattr(sys, "platform", platform_value)
    assert current_host() is expected


def test_current_host_rejects_an_unknown_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unrecognised platform is reported instead of guessed."""
    monkeypatch.setattr(sys, "platform", "freebsd13")
    with pytest.raises(ValueError, match="freebsd13"):
        current_host()


def test_host_name_rejects_an_unknown_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The canonical host name refuses an unsupported platform without a fallback."""
    monkeypatch.delenv("NUCLEUS_HOST", raising=False)
    monkeypatch.setattr(sys, "platform", "freebsd13")
    with pytest.raises(ValueError, match="freebsd13"):
        host_name()

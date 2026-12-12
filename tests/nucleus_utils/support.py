"""Helpers the ``nucleus utils`` suites share across the three hosts."""

from pathlib import Path

import pytest

"""Public API of this module."""
__all__ = ("point_home",)


def point_home(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """Point ``Path.home`` and the XDG directories at ``home`` on this host.

    WHY both home variables: POSIX expands ``~`` from ``HOME``, while ``ntpath``
    reads ``USERPROFILE`` first, so a suite that set only ``HOME`` redirected
    nothing on the Windows runner and every verb read the real profile.

    WHY the XDG directories too: a verb resolves its config directory through
    ``XDG_CONFIG_HOME`` or ``XDG_DATA_HOME`` before falling back to the home, and
    the macOS and Linux runners export ``XDG_CONFIG_HOME``, so a suite that pinned
    only the home wrote into the runner's real profile.
    """
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))

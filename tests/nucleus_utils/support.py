"""Helpers the ``nucleus utils`` suites share across the three hosts."""

from pathlib import Path

import pytest

"""Public API of this module."""
__all__ = ("point_home",)


def point_home(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """Point ``Path.home`` at ``home`` on this host.

    WHY both variables: POSIX expands ``~`` from ``HOME``, while ``ntpath``
    reads ``USERPROFILE`` first, so a suite that set only ``HOME`` redirected
    nothing on the Windows runner and every verb read the real profile.
    """
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

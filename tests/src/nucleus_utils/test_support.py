"""Behaviour of the helpers the ``nucleus utils`` suites share."""

import os
from pathlib import Path

import pytest

from tests.src.nucleus_utils.support import point_home

"""Public API of this test module (empty)."""
__all__ = ()


def test_point_home_redirects_every_spelling_of_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Path.home`` and both XDG directories follow the request on this host."""
    point_home(monkeypatch, tmp_path)

    assert Path.home() == tmp_path
    # WHY: ntpath reads USERPROFILE first, so the Windows runner needs it too.
    assert os.environ["USERPROFILE"] == str(tmp_path)
    # WHY: the macOS and Linux runners export XDG_CONFIG_HOME, and a verb prefers
    # it to the home, so the home alone redirected nothing there.
    assert os.environ["XDG_CONFIG_HOME"] == str(tmp_path / ".config")
    assert os.environ["XDG_DATA_HOME"] == str(tmp_path / ".local" / "share")

"""Behaviour of the helpers the ``nucleus utils`` suites share."""

import os
from pathlib import Path

import pytest

from tests.nucleus_utils.support import point_home

"""Public API of this test module (empty)."""
__all__ = ()


def test_point_home_redirects_both_spellings_of_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``Path.home`` follows the request on the host that ran it."""
    point_home(monkeypatch, tmp_path)

    assert Path.home() == tmp_path
    # WHY: ntpath reads USERPROFILE first, so the Windows runner needs it too.
    assert os.environ["USERPROFILE"] == str(tmp_path)

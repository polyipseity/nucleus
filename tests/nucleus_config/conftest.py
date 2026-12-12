"""Fixtures that keep every config test away from the host's real configuration.

``HOME`` is redirected into ``tmp_path`` and the resolved file path is replaced
outright, so no suite can read or write ``~/.local/state/nucleus/config.json``.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus_config import store

"""Public API of this test configuration module (empty)."""
__all__ = ()

"""The unpatched resolver, which still reads the temporary ``HOME``."""
_REAL_CONFIG_PATH = store.config_path


@pytest.fixture(autouse=True)
def _isolated_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the command at a temporary home and a temporary config file.

    WHY both spellings: ``pathlib`` expands ``~`` from ``HOME`` on POSIX and from
    ``USERPROFILE`` on Windows, so one alone redirected nothing on the Windows
    runner.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(store, "config_path", lambda: home / "config.json")
    return home


@pytest.fixture
def real_config_path() -> Callable[[], Path]:
    """Return the unpatched resolver, so ``HOME`` alone decides the path."""
    return _REAL_CONFIG_PATH


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    """Return the temporary file the stubbed path resolves to."""
    return tmp_path / "home" / "config.json"

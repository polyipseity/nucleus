"""The update command's USER root resolves through the shared core roots."""

from pathlib import Path

import pytest

from nucleus.core import roots
from nucleus.core.platform_ import current_host
from nucleus_update import context

"""Public API of this test module (empty)."""
__all__ = ()


def test_user_root_honours_the_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``NUCLEUS_USER_ROOT`` is the root the activation handed this process."""
    override = tmp_path / "override"
    monkeypatch.setenv(roots.USER_ROOT_ENV, str(override))
    assert context.user_root() == override


def test_user_root_agrees_with_core_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The update command returns whatever the shared resolver returns."""
    shared = tmp_path / "shared"
    monkeypatch.setattr(roots, "user_root", lambda _host: shared)
    assert context.user_root() == roots.user_root(current_host())

"""The macOS app-registry steps run the shared owner against the live checkout."""

from pathlib import Path

import pytest

from nucleus.core.repo import RepositoryError
from nucleus_macos import _support, app_autostart, menu_bar

"""Public API of this test module (empty)."""
__all__ = ()


def test_app_autostart_converges_the_live_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step forwards ``apply`` and the resolved checkout to the owner."""
    seen: list[tuple[tuple[str, ...], Path]] = []
    monkeypatch.setattr(app_autostart, "repository_root", lambda: tmp_path)

    def _record(argv: tuple[str, ...], *, root: Path) -> int:
        """Record the action and registry root one call would use."""
        seen.append((argv, root))
        return 0

    monkeypatch.setattr(app_autostart.autostart, "run", _record)
    assert app_autostart.run(("ignored",)) == 0
    assert seen == [(("apply",), tmp_path)]


def test_menu_bar_converges_the_live_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step forwards ``apply`` and the resolved checkout to the owner."""
    seen: list[tuple[tuple[str, ...], Path]] = []
    monkeypatch.setattr(menu_bar, "repository_root", lambda: tmp_path)

    def _record(argv: tuple[str, ...], *, root: Path) -> int:
        """Record the action and registry root one call would use."""
        seen.append((argv, root))
        return 0

    monkeypatch.setattr(menu_bar.menu_bar, "run", _record)
    assert menu_bar.run(("ignored",)) == 0
    assert seen == [(("apply",), tmp_path)]


def test_an_unresolvable_checkout_fails_the_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A checkout that cannot be found is a hard activation failure."""

    def _raise() -> Path:
        """Report that no live checkout was found."""
        raise RepositoryError("no checkout")

    monkeypatch.setattr(app_autostart, "repository_root", _raise)
    with pytest.raises(_support.ActivationError):
        app_autostart.run(())

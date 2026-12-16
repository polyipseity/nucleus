"""The macOS app-registry steps run the shared owner against the live checkout."""

import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus.core.repo import RepositoryError
from nucleus_apply import activation as apply_activation
from nucleus_macos import _support, app_autostart, menu_bar

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[2]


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


def test_the_macbook_activation_calls_the_app_autostart_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step no activation names never runs, however well it converges."""
    activation = (_REPO_ROOT / "src/hosts/MacBook/activation.nix").read_text(
        encoding="utf-8"
    )
    assert re.search(
        r'^[ \t]*"\$\{nucleusApps\.nucleus-apply\}/bin/nucleus-apply" '
        r'internal postActivation "\$\{pathsJsonFile\}"$',
        activation,
        re.MULTILINE,
    )
    assert "configure_app_autostart" in apply_activation._HOOKS["postActivation"]
    calls: list[tuple[str, ...]] = []

    def run(argv: Sequence[str]) -> int:
        """Record the argv app_autostart receives and answer success."""
        calls.append(tuple(argv))
        return 0

    monkeypatch.setattr(app_autostart, "run", run)
    paths = apply_activation.ActivationPaths(
        system_log_dir=tmp_path / "logs",
        system_log_dirs=(),
        user_log_dirs=(),
        chown_log_dirs=(),
        user_log_dir_suffix="logs",
        apple_sdk_enhanced=tmp_path / "sdk",
        toolchain_link_dir=tmp_path / "links",
        toolchain_targets_json="{}",
        symlink_farm_entries=(),
        command_line_tools_log=tmp_path / "clt.log",
        symlink_farm_log=tmp_path / "farm.log",
    )
    assert apply_activation.configure_app_autostart(paths) == 0
    assert calls == [()]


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

"""Behaviour of the static command map in ``nucleus.store``."""

import importlib
from types import ModuleType

import pytest

from nucleus import Invocation, store
from nucleus.core.flags import COMMAND_FLAGS

"""Public API of this test module (empty)."""
__all__ = ()


def test_darwin_command_map_names_every_command_package() -> None:
    """Every command on macOS and Linux imports the package named for it."""
    modules = store.command_modules("darwin")
    assert set(modules) == set(COMMAND_FLAGS)
    assert modules == {name: f"nucleus_{name}" for name in COMMAND_FLAGS}


def test_windows_command_map_routes_apply_to_the_windows_entry() -> None:
    """Windows runs its own apply entry, and every other command is unchanged."""
    windows = store.command_modules("win32")
    posix = store.command_modules("darwin")
    assert set(windows) == set(posix)
    assert windows["apply"] == "nucleus_windows.entry"
    assert {name for name in windows if windows[name] != posix[name]} == {"apply"}


def test_store_main_help_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``store.main`` prints the usage and exits 0 without resolving a command."""
    assert store.main(Invocation("nucleus", ("--help",), frozenset(), {})) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("nucleus: declarative cross-host provisioning\n")
    assert "Commands:" in captured.out


def test_store_main_dispatches_to_the_mapped_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A command call reaches the mapped module's ``main`` with the original args."""
    seen: list[Invocation] = []
    module = ModuleType("nucleus_logs_fake")

    def handle(invocation: Invocation) -> int:
        """Record the invocation and return success."""
        seen.append(invocation)
        return 0

    vars(module)["main"] = handle

    def import_module(name: str) -> ModuleType:
        """Return the fake module for the command package the map names."""
        assert name == "nucleus_logs"
        return module

    monkeypatch.setattr(importlib, "import_module", import_module)
    invocation = Invocation(
        "nucleus", ("--scope", "user", "logs", "detail"), frozenset(), {}
    )
    assert store.main(invocation) == 0
    assert seen == [
        Invocation(
            "logs",
            ("detail",),
            frozenset({"scope"}),
            {"scope": "user"},
        )
    ]

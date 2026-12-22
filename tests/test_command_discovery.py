"""Tests that all 14 command entry points resolve through importlib.metadata."""

from importlib.metadata import entry_points

import pytest

"""Public API of this test module (empty)."""
__all__ = ()

"""Subcommand names the dispatcher must discover."""
_EXPECTED = (
    "ai",
    "apply",
    "bootstrap",
    "check",
    "cloud",
    "config",
    "gc",
    "logs",
    "packages",
    "svc",
    "test",
    "update",
    "utils",
    "vm",
)


@pytest.mark.anyio
async def test_all_command_entry_points_resolve() -> None:
    """The installed distribution exposes exactly the 14 expected commands."""
    found = tuple(sorted(ep.name for ep in entry_points(group="nucleus.commands")))
    assert found == tuple(sorted(_EXPECTED)), f"discovered {found}"


@pytest.mark.anyio
async def test_every_command_module_imports() -> None:
    """Every discovered entry point imports without side effects."""
    for ep in entry_points(group="nucleus.commands"):
        assert ep.load() is not None, ep.name

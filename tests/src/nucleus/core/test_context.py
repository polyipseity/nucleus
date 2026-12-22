"""Behavioural tests for `nucleus.core.context`."""

from collections.abc import MutableMapping
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from nucleus.core.context import Context, ContextValue
from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots

"""Public API of this test module (empty)."""
__all__ = ()

"""Root paths that exist only as text, so no test touches the filesystem."""
_ROOTS = Roots(user=Path("/nucleus/user"), system=Path("/nucleus/system"))


def _context(values: dict[str, ContextValue] | None = None) -> Context:
    """Return a context for a fixed host and roots."""
    return Context(host=Host.MACOS, roots=_ROOTS, values=values if bool(values) else {})


def test_get_returns_a_stored_value() -> None:
    """A value set by an earlier step is readable by a later one."""
    assert _context({"region": "eu"}).get("region") == "eu"


def test_get_returns_none_for_an_absent_key() -> None:
    """An optional display value that no step set reads as absent."""
    assert _context().get("region") is None


def test_require_returns_a_stored_value() -> None:
    """A required value comes back as stored."""
    assert _context({"region": "eu"}).require("region") == "eu"


def test_require_names_a_missing_key() -> None:
    """A step that cannot proceed without a value gets the key in the error."""
    with pytest.raises(KeyError, match="region"):
        _context().require("region")


def test_values_cover_each_context_value_type() -> None:
    """Strings, numbers, flags, absence, and paths are all storable unchanged."""
    context = _context(
        {
            "flag": True,
            "missing": None,
            "path": Path("/nucleus/config"),
            "retries": 3,
            "region": "eu",
        }
    )
    assert context.get("flag") is True
    assert context.get("missing") is None
    assert context.get("path") == Path("/nucleus/config")
    assert context.get("retries") == 3
    assert context.get("region") == "eu"


def test_values_are_copied_at_construction() -> None:
    """A caller that keeps its dictionary cannot change the context afterwards."""
    source: dict[str, ContextValue] = {"region": "eu"}
    context = _context(source)
    source["region"] = "us"
    assert context.get("region") == "eu"


def test_values_are_read_only() -> None:
    """The exposed mapping refuses mutation, so shared state cannot be changed in place."""
    values = _context({"region": "eu"}).values
    assert not isinstance(values, MutableMapping)


def test_context_is_frozen() -> None:
    """Replacing a field needs a new context, not a mutation."""
    context = _context()
    with pytest.raises(FrozenInstanceError):
        context.__setattr__("host", Host.LINUX)


def test_host_and_roots_are_preserved() -> None:
    """The two fields a step reads without a key keep their exact values."""
    context = _context()
    assert context.host is Host.MACOS
    assert context.roots == _ROOTS

"""The step context: the state every provisioning step shares.

A context is immutable once built, so a step cannot change another step's view
of the host, the roots, or the values collected earlier in the run.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots

"""Public API of this module."""
__all__ = ("Context", "ContextValue")


type ContextValue = str | int | bool | None | Path


@dataclass(frozen=True, slots=True)
class Context:
    """The host, its roots, and the named values a step reads."""

    host: Host
    roots: Roots
    values: Mapping[str, ContextValue]

    def __post_init__(self) -> None:
        """Copy ``values`` behind a read-only proxy, so callers cannot mutate shared state."""
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    def get(self, key: str) -> ContextValue | None:
        """Return the value stored under ``key``, or ``None`` when absent."""
        return self.values.get(key)

    def require(self, key: str) -> ContextValue:
        """Return the value stored under ``key``, raising ``KeyError`` when absent."""
        if key not in self.values:
            raise KeyError(key)
        return self.values[key]

"""The ``nucleus svc`` command: list and control nucleus services."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus_svc.cli import main as main

"""Public API of this module."""
__all__ = ("main",)


def __getattr__(name: str) -> object:
    """Resolve ``main`` lazily to the ``nucleus_svc.cli`` entry point."""
    # WHY: the NixOS activation bundle imports ``nucleus_svc.context`` under a
    # bare Python without PyYAML, so ``nucleus_svc.cli`` must not import
    # eagerly; PEP 562 resolves ``main`` only when dispatch asks for it.
    if name == "main":
        return importlib.import_module("nucleus_svc.cli").main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

"""The ``nucleus svc`` command: list and control nucleus services."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus_svc.cli import COMMAND_SPEC as COMMAND_SPEC
    from nucleus_svc.cli import main as main

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")


def __getattr__(name: str) -> object:
    """Resolve ``main`` and ``COMMAND_SPEC`` lazily to the ``nucleus_svc.cli`` module."""
    # WHY: the NixOS activation bundle imports ``nucleus_svc.context`` under a
    # bare Python without PyYAML, so ``nucleus_svc.cli`` must not import
    # eagerly; PEP 562 resolves these attributes only when dispatch asks.
    if name in ("main", "COMMAND_SPEC"):
        return getattr(importlib.import_module("nucleus_svc.cli"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

"""The ``nucleus check`` command: repository validation steps and their runner."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus_check.cli import COMMAND_SPEC as COMMAND_SPEC
    from nucleus_check.cli import main as main

"""Public API of this package."""
__all__ = ("COMMAND_SPEC", "main")


def __getattr__(name: str) -> object:
    """Resolve ``main`` and ``COMMAND_SPEC`` lazily to the ``nucleus_check.cli`` module."""
    # WHY: ``python -m nucleus_check.instruction_byte_cap`` imports the package
    # before the module, so an eager ``cli`` import would load the cap module
    # early and trigger a runpy RuntimeWarning; PEP 562 resolves only on demand.
    if name in ("main", "COMMAND_SPEC"):
        return getattr(importlib.import_module("nucleus_check.cli"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

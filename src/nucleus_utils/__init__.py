"""The ``nucleus utils`` command: file utilities, activation bookkeeping, and the harness bridge."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus_utils.cli import main as main

"""Public API of this module."""
__all__ = ("main",)


def __getattr__(name: str) -> object:
    """Resolve ``main`` lazily to the ``nucleus_utils.cli`` entry point."""
    # WHY: the activation bundle imports ``nucleus_utils.trust_*`` under a bare
    # Python without PyYAML, so ``nucleus_utils.cli`` must not import eagerly;
    # PEP 562 resolves ``main`` only when dispatch asks for it.
    if name == "main":
        return importlib.import_module("nucleus_utils.cli").main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

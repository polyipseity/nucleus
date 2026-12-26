"""The ``nucleus utils`` command: file utilities, activation bookkeeping, and the harness bridge."""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nucleus_utils.cli import COMMAND_SPEC as COMMAND_SPEC
    from nucleus_utils.cli import main as main

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")


def __getattr__(name: str) -> object:
    """Resolve ``main`` and ``COMMAND_SPEC`` lazily to ``nucleus_utils.cli``."""
    # WHY: the activation bundle imports ``nucleus_utils.trust_*`` under a bare
    # Python without PyYAML, so ``nucleus_utils.cli`` must not import eagerly;
    # PEP 562 resolves these attributes only when dispatch or completion asks.
    if name in ("main", "COMMAND_SPEC"):
        return getattr(importlib.import_module("nucleus_utils.cli"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

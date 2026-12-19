"""The ``nucleus_macos`` step dispatcher: import one step module and run it."""

import importlib
from collections.abc import Sequence

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("main",)


def main(argv: Sequence[str]) -> int:
    """Import the module named by ``argv[0]`` and run its step with the rest."""
    if not argv:
        _support.error("nucleus apply internal macos", "no step module given")
        return 2
    module = importlib.import_module(f"nucleus_macos.{argv[0]}")
    return _support.entry(module.run, argv[1:])

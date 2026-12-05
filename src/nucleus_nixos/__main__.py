"""Run one ported NixOS activation step by module name."""

import importlib
import sys
from collections.abc import Sequence

from nucleus_nixos import _support

"""Public API of this module."""
__all__ = ("main",)


def main(argv: Sequence[str]) -> int:
    """Import the module named by ``argv[0]`` and run its step with the rest."""
    if not argv:
        _support.error("nucleus-nixos", "no step module given")
        return 2
    module = importlib.import_module(f"nucleus_nixos.{argv[0]}")
    return _support.entry(module.run, argv[1:])


raise SystemExit(main(sys.argv[1:]))

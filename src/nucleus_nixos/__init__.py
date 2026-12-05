"""Ported NixOS activation steps.

Each module exposes ``run(argv) -> int`` and Nix calls the package as
``python -m nucleus_nixos <module> <args>``. The modules use only the standard
library, so the activation bundle needs no third-party Python packages.
"""

"""Public API of this module."""
__all__: tuple[str, ...] = ()

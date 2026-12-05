"""Ported macOS activation steps.

Each module exposes ``run(argv) -> int`` and is reached through the thin shell
shim that Nix still names by store path. The modules use only the standard
library, so the activation bundle needs no third-party Python packages.
"""

"""Public API of this module."""
__all__: tuple[str, ...] = ()

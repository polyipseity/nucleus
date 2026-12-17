"""Ported macOS activation steps and interactive shell hooks.

Activation step modules expose ``run(argv) -> int`` and are reached through the
thin shell shim that Nix still names by store path. Hook helpers live beside
them and are called from ``nucleus utils shell``. The modules use only the
standard library, so the activation bundle needs no third-party Python packages.
"""

"""Public API of this module."""
__all__: tuple[str, ...] = ()

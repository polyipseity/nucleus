"""Android lifecycle and post-provision configuration."""

from nucleus_vm import console
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("configure", "reset", "upgrade")


def upgrade(options: Options) -> int:
    """Replace an Android OS image; not yet ported in this slice."""
    raise console.VmError("upgrade is not ported yet")


def reset(options: Options) -> int:
    """Factory-reset Android user state; not yet ported in this slice."""
    raise console.VmError("reset is not ported yet")


def configure(options: Options) -> int:
    """Apply Android post-provision settings; not yet ported in this slice."""
    raise console.VmError("android-config is not ported yet")

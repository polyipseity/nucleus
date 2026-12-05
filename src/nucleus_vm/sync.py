"""``sync``: refreshing generated VM configuration."""

from nucleus_vm import console
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("run",)


def run(options: Options) -> int:
    """Refresh VM configuration; not yet ported in this slice."""
    raise console.VmError("sync is not ported yet")

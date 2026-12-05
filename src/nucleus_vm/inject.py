"""``inject``: writing per-VM identity onto a stopped disk."""

from nucleus_vm import console
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("run",)


def run(options: Options) -> int:
    """Inject guest identity; not yet ported in this slice."""
    raise console.VmError("inject is not ported yet")

"""``setup`` and ``build-system``: images, disks, and bundles."""

from nucleus_vm import console
from nucleus_vm.options import Options

"""Public API of this module."""
__all__ = ("build_system", "setup")


def setup(options: Options) -> int:
    """Provision this host's VMs; not yet ported in this slice."""
    raise console.VmError("setup is not ported yet")


def build_system(options: Options) -> int:
    """Build a type-scoped system image; not yet ported in this slice."""
    raise console.VmError("build-system is not ported yet")

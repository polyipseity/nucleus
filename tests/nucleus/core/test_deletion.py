"""The shared transport order the deletion modules iterate."""

from nucleus.core.deletion import DELETION_TRANSPORTS
from nucleus_gc import deletion as gc_deletion
from nucleus_logs import deletion as logs_deletion
from nucleus_vm import deletion as vm_deletion

"""Public API of this test module (empty)."""
__all__ = ()


def test_deletion_modules_share_one_transport_order() -> None:
    """Every deletion module iterates the same constant, so none can drift."""
    assert gc_deletion.DELETION_TRANSPORTS is DELETION_TRANSPORTS
    assert logs_deletion.DELETION_TRANSPORTS is DELETION_TRANSPORTS
    assert vm_deletion.DELETION_TRANSPORTS is DELETION_TRANSPORTS

"""The NixOS post-activation jobs: none, and the reason there are none.

The macOS arm of the shared runner defers steps whose write only persists from a
live user session, where Full Disk Access is granted and the PassKit daemon stops
reverting. NixOS has no such step: its activation hooks run as root inside
``nixos-rebuild switch`` and write the per-user payload from there
(``src/nucleus_nixos/host/activation.nix``), and no NixOS setting nucleus deploys
is a ``defaults`` domain that a root process tree is denied. This module exists so
the apply names a job list on every host, and the list stays the place a NixOS job
appears when one is needed. A job here also needs
``src/nucleus_nixos/__main__.py``, the ``python -m nucleus_nixos <module>``
dispatcher the package ships.
"""

from nucleus.core.post_activation import Job

"""Public API of this module."""
__all__ = ("JOBS",)

"""The jobs, in order: empty because no NixOS step needs a user session."""
# WHY: the NixOS activation hooks write the per-user payload as root inside the
# rebuild and no NixOS setting is a domain that tree is denied, so nothing needs
# deferring; a job appears here when something does.
JOBS: tuple[Job, ...] = ()

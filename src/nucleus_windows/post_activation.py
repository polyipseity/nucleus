"""The Windows post-activation jobs: none, and the reason there are none.

The macOS arm of the shared runner defers steps that only persist in a live user
session. The Windows apply already runs as the logged-in user, so it defers
nothing; this module exists so the apply names a job list on every host, and the
list stays the place a Windows job appears when one is needed. A job here also needs
``src/nucleus_windows/__main__.py``, the ``python -m nucleus_windows <module>``
dispatcher ``src/nucleus_macos/__main__.py`` provides.
"""

from nucleus.core.post_activation import Job

"""Public API of this module."""
__all__ = ("JOBS",)

"""The jobs, in order: empty because no Windows step needs a user session."""
# WHY: the Windows apply already runs as the logged-in user, so no job needs
# deferring; a job appears here when one does.
JOBS: tuple[Job, ...] = ()

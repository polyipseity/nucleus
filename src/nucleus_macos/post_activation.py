"""The macOS post-activation jobs: the three steps only a user session persists.

WHY these run after the rebuild, in the operator's own session: Full Disk Access
is lost inside the sudo process tree of ``darwin-rebuild switch``, so a
``defaults`` write made there is not permitted, and the PassKit daemon reverts
writes made during it. Both defects go away in the logged-in user's session,
which is the reason these three steps never became activation-time commands.
"""

from nucleus.core.post_activation import Job

"""Public API of this module."""
__all__ = ("JOBS",)

"""The three jobs, in the order they run: universal access, Safari, then Passwords."""
# WHY post-activation user jobs (last resort): Full Disk Access is lost inside the
# sudo tree of ``darwin-rebuild switch``, and the PassKit daemon reverts writes made
# during it, so only the logged-in session persists these values.
JOBS: tuple[Job, ...] = (
    Job(name="macos-configure-universal-access", module="universal_access"),
    Job(name="macos-configure-safari-defaults", module="safari_defaults"),
    # WHY last: the PassKit daemon reverts writes made during the rebuild, so the
    # Passwords policy values only persist from a live user-session context.
    Job(name="macos-configure-passwords-defaults", module="passwords_defaults"),
)

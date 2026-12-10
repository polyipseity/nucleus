"""``skills``: the activation-side convergence of ``~/.agents/skills``.

:mod:`nucleus.core.skills` owns both provenances: the committed skills linked
from the agents overlay, and the fetched skills a ClawHub manifest lists. This
verb exposes the fetched half to the activation that used to run
``sync-clawhub-skills.sh``. The committed half stays on the Windows apply path,
which binds that host's ``icacls`` delete protection.

The checkout root is the one the activation already resolved, so the manifest is
read from the live checkout rather than a store snapshot.
"""

import sys
from pathlib import Path

from nucleus.core import skills as skills_owner
from nucleus.core import user_overlay
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``skills`` verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.SKILLS)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "clawhub":
        return _clawhub(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.SKILLS)
    return 1


def _clawhub(args: tuple[str, ...]) -> int:
    """Install the fetched slugs and remove the ones the manifest dropped."""
    if len(args) != 2:
        sys.stderr.write(usage.SKILLS)
        return 1
    repo_root = Path(args[0])
    user = args[1]
    try:
        skills_owner.clawhub_skills(
            skills_owner.skills_dir(),
            skills_owner.manifest_path(user, repo_root),
            enabled=True,
        )
    except (skills_owner.ClawHubError, user_overlay.ConfigResolveError) as cause:
        error(str(cause))
        return 1
    return 0

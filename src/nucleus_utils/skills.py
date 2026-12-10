"""``skills``: the activation-side convergence of ``~/.agents/skills``.

:mod:`nucleus.core.skills` owns both provenances: the committed skills linked
from the agents overlay, and the fetched skills a ClawHub manifest lists.
``committed`` is the POSIX activation step that used to be
``install-agent-skills.sh``, and ``clawhub`` replaces ``sync-clawhub-skills.sh``.
The Windows apply converges the same directory in process through the core
module, and binds that host's ``icacls`` delete protection there.

The checkout root is the one the activation already resolved, so the manifest and
the overlay entries are read from the live checkout rather than a store snapshot.
"""

import sys
from pathlib import Path

from nucleus.core import repo, user_overlay
from nucleus.core import skills as skills_owner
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
    if verb == "committed":
        return _committed(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.SKILLS)
    return 1


def _committed(args: tuple[str, ...]) -> int:
    """Link every committed skill, layering any optional extra source on top.

    The extra source is how the superpowers bundle's skills reach the same
    directory; it is optional because it only exists once the plugin that
    carries it is provisioned.
    """
    if len(args) not in (2, 3):
        sys.stderr.write(usage.SKILLS)
        return 1
    user = args[1]
    extra = args[2] if len(args) == 3 else ""
    try:
        live = repo.live_root(Path(args[0]))
        skills_owner.committed_skills(
            skills_owner.skills_dir(),
            skills_owner.sources(user, live, (extra,) if extra else ()),
            enabled=True,
        )
    except (
        repo.RepositoryError,
        skills_owner.SkillsError,
        user_overlay.ConfigResolveError,
    ) as cause:
        error(str(cause))
        return 1
    return 0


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

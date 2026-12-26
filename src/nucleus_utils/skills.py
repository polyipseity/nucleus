"""``skills``: the activation-side convergence of ``~/.agents/skills``.

:mod:`nucleus.core.skills` owns both provenances: the committed skills linked
from the agents overlay, and the fetched skills a ClawHub manifest lists.
``committed`` converges the committed links, and ``clawhub`` syncs the fetched
skills. The Windows apply converges the same directory in process through the
core module, and binds that host's ``icacls`` delete protection there.

The checkout root is the one the activation already resolved, so the manifest and
the overlay entries are read from the live checkout rather than a store snapshot.
"""

from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import repo, user_overlay
from nucleus.core import skills as skills_owner
from nucleus.core.cli import Parsed
from nucleus_utils.console import error
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)


def run(parsed: Parsed) -> int:
    """Dispatch one ``skills`` verb from the parsed invocation."""
    verb = require_action(parsed, ("clawhub", "committed"))
    try:
        if verb == "clawhub":
            return _clawhub(parsed)
        if verb == "committed":
            return _committed(parsed)
    except (
        repo.RepositoryError,
        skills_owner.SkillsError,
        skills_owner.ClawHubError,
        user_overlay.ConfigResolveError,
    ) as cause:
        error(str(cause))
        return 1
    raise RuntimeError(f"unexpected skills command {verb}")


def _committed(parsed: Parsed) -> int:
    """Link every committed skill, layering any optional extra source on top."""
    user = core_cli.value(parsed, "user")
    extra = (
        core_cli.value(parsed, "extra-skills-source")
        if "extra-skills-source" in parsed.values
        else ""
    )
    live = repo.live_root(Path(core_cli.value(parsed, "repo-root")))
    skills_owner.committed_skills(
        skills_owner.skills_dir(),
        skills_owner.sources(user, live, (extra,) if extra else ()),
        enabled=True,
    )
    return 0


def _clawhub(parsed: Parsed) -> int:
    """Install the fetched slugs and remove the ones the manifest dropped."""
    repo_root = Path(core_cli.value(parsed, "repo-root"))
    user = core_cli.value(parsed, "user")
    skills_owner.clawhub_skills(
        skills_owner.skills_dir(),
        skills_owner.manifest_path(user, repo_root),
        enabled=True,
    )
    return 0

"""``dev-repos``: the activation-side provisioning of ``~/dev`` checkouts.

``provision-dev-repos.sh`` with its ``dev-repos-provision.sh`` library read the
serialized ``config.nucleus.devRepos`` document, linked or cloned each declared
repository, then initialised the submodules of each declared directory. This verb
takes the same document, so the Nix side stays pure data and no longer passes
``jq`` to parse it.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import dev_repos, jsonio
from nucleus.core.dev_repos import CatalogError, report, run_git
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.symlinks import SymlinkFlagError, protect_symlink, unprotect_symlink
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The delete-protection pair every managed dev symlink is given on POSIX."""
_PROTECTION = dev_repos.Protection(set=protect_symlink, clear=unprotect_symlink)


def run(args: tuple[str, ...]) -> int:
    """Dispatch one dev-repos verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.DEV_REPOS)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "provision":
        return _provision(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.DEV_REPOS)
    return 1


def _provision(args: tuple[str, ...]) -> int:
    """Provision each declared repository and submodule directory."""
    if len(args) != 4:
        sys.stderr.write(usage.DEV_REPOS)
        return 1
    document = _document(args[3])
    if document is None:
        return 1
    try:
        failures = dev_repos.converge(
            Path(args[0]),
            _rows(document, "repositories"),
            enabled=document.get("enable") is True,
            submodule_directories=_rows(document, "submoduleDirectories"),
            effects=_effects(args[1], args[2]),
            protection=_PROTECTION,
        )
    except CatalogError as cause:
        error(str(cause))
        return 1
    except (OSError, SymlinkFlagError) as cause:
        error(str(cause))
        return 1
    report(None, "completed provisioning dev repositories and submodules")
    if failures:
        report(
            Level.WARNING,
            f"completed with {failures} non-fatal error(s); see messages above.",
        )
    return 0


def _document(raw: str) -> Mapping[str, JSON] | None:
    """Parse the ``devRepos`` document, reporting anything but a JSON object."""
    try:
        parsed: JSON = jsonio.loads(raw, source="dev-repos")
    except ValueError as cause:
        error(str(cause))
        return None
    if not isinstance(parsed, Mapping):
        error("dev-repos provision: expected a JSON object")
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, JSON]", parsed)


def _rows(document: Mapping[str, JSON], key: str) -> tuple[Mapping[str, JSON], ...]:
    """Return ``document``'s list of objects under ``key``, which may be absent."""
    value = document.get(key)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise CatalogError(f"dev-repos provision: '{key}' must be a JSON array")
    rows: list[Mapping[str, JSON]] = []
    for item in cast("list[JSON]", value):
        if not isinstance(item, Mapping):
            raise CatalogError(
                f"dev-repos provision: every '{key}' entry must be a JSON object"
            )
        rows.append(cast("Mapping[str, JSON]", item))
    return tuple(rows)


def _effects(git: str, ssh_command: str) -> dev_repos.Effects:
    """Return the effects bound to ``git`` and to the calling user's filesystem."""
    # WHY the whole environment: `process.run` passes `env` in place of the
    # inherited one, and git reads its own configuration from it.
    env = {**os.environ, "GIT_SSH_COMMAND": ssh_command} if ssh_command else None
    return dev_repos.Effects(
        git=lambda arguments: run_git(git, arguments, env),
        link=lambda target, source: target.symlink_to(
            source, target_is_directory=source.is_dir()
        ),
        remove=lambda path: path.unlink(),
    )

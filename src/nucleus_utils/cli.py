"""The ``nucleus utils`` subcommand table and its two usage-first paths."""

import sys
from collections.abc import Callable, Mapping
from types import MappingProxyType

from nucleus import Invocation
from nucleus_utils import (
    agents,
    artifacts,
    clipboard,
    completions,
    configs,
    dev_repos,
    editors,
    harness,
    hermes,
    metadata,
    output,
    pdf,
    secrets,
    shell,
    skills,
    symlinks,
    usage,
    user_config,
    wallpapers,
)
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("main",)

"""How a subcommand receives the arguments after its name."""
type Handler = Callable[[tuple[str, ...]], int]

"""The subcommands this command dispatches, keyed by the token a caller writes."""
_SUBCOMMANDS: Mapping[str, Handler] = MappingProxyType(
    {
        "agents": agents.run,
        "artifacts": artifacts.run,
        "copy-to-clipboard": clipboard.run,
        "configs": configs.run,
        "dev-repos": dev_repos.run,
        "editors": editors.run,
        "harness": harness.run,
        "hermes-backup": hermes.run,
        "hermes-restore": hermes.run_restore,
        "install-zsh-completions": completions.run,
        "optimize-pdf": pdf.run,
        "output": output.run,
        "secrets": secrets.run,
        "shell": shell.run,
        "skills": skills.run,
        "strip-metadata": metadata.run,
        "symlinks": symlinks.run,
        "user-config": user_config.run,
        "wallpaper": wallpapers.run,
    }
)


def main(invocation: Invocation) -> int:
    """Dispatch one ``nucleus utils`` call and return its exit code.

    A bare invocation and ``-h``/``--help`` print the top-level usage and exit
    0, so the first run is discoverable and harmless. An unknown subcommand is
    an error and exits 1, as the shell command did.
    """
    args = invocation.args
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.COMMAND)
        return 0
    subcommand = args[0]
    handler = _SUBCOMMANDS.get(subcommand)
    if handler is None:
        error(f"unknown subcommand: {subcommand}")
        sys.stderr.write(usage.COMMAND)
        return 1
    return handler(args[1:])

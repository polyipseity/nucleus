"""The ``nucleus utils`` command: declarative grammar and dispatch."""

from collections.abc import Callable, Mapping
from types import MappingProxyType

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import CommandSpec, Parsed, Subcommand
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
    user_config,
    wallpapers,
)
from nucleus_utils.spec import COMMAND_SPEC

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""How a subcommand receives the arguments after its name."""
type Handler = Callable[[Parsed], int]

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
    """Run ``nucleus utils`` and return its exit code."""
    try:
        parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        if not parsed.command:
            raise core_cli.UsageError(
                "missing subcommand", core_cli.render_usage(COMMAND_SPEC)
            )
        name = parsed.command[0]
        handler = _SUBCOMMANDS.get(name)
        if handler is None:
            raise core_cli.UsageError(
                f"unknown command '{name}'", core_cli.render_usage(COMMAND_SPEC)
            )
        node: CommandSpec | Subcommand = COMMAND_SPEC
        for part in parsed.command:
            match = next(
                (child for child in node.subcommands if child.name == part), None
            )
            if match is None:
                break
            node = match
        if node.subcommands:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        return handler(parsed)
    except core_cli.UsageError as failure:
        return core_cli.fail_usage(COMMAND_SPEC, failure)

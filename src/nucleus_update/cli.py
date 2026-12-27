"""The ``nucleus update`` entry point: dispatch, the two subcommands, and the exit code.

The first word names the subcommand; absence defaults to ``update``, and update
flags written before a subcommand belong to that default action.
"""

import sys
from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import CommandSpec, Option, Parsed, Subcommand
from nucleus_update import console, context, flake, lockfile, sections

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The ``--help`` option: Show help."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""Options for the ``update`` command."""
_UPDATE_OPTIONS = (
    Option(
        long="--flake",
        short=None,
        dest="flake",
        takes_value=False,
        help="Control nix flake update.",
    ),
    Option(
        long="--no-flake",
        short=None,
        dest="flake",
        takes_value=False,
        negates="flake",
        help="Skip nix flake update.",
    ),
    Option(
        long="--sops",
        short=None,
        dest="sops",
        takes_value=False,
        help="Control sops updatekeys.",
    ),
    Option(
        long="--no-sops",
        short=None,
        dest="sops",
        takes_value=False,
        negates="sops",
        help="Skip sops updatekeys.",
    ),
    Option(
        long="--force",
        short=None,
        dest="force",
        takes_value=False,
        help="Bypass the 14-day nixpkgs age guard.",
    ),
)

"""The ``--list-sections`` option listing update sections."""
_LIST_SECTIONS = Option(
    long="--list-sections",
    short=None,
    dest="list_sections",
    takes_value=False,
    help="Print valid section names, one per line.",
)

"""Options for lockfile update commands."""
_LOCKFILE_OPTIONS = (
    Option(
        long="--sections",
        short=None,
        dest="sections",
        takes_value=True,
        help="Comma-separated section names to update.",
        metavar="LIST",
        value_source="sections",
    ),
    Option(
        long="--verify",
        short=None,
        dest="verify",
        takes_value=False,
        help="Check for updates without writing.",
    ),
    Option(
        long="--verify-installed",
        short=None,
        dest="verify_installed",
        takes_value=False,
        help="Verify installed tool versions against the pinned lockfile sections.",
    ),
    _LIST_SECTIONS,
)

"""The declarative grammar of ``nucleus update``."""
COMMAND_SPEC = CommandSpec(
    name="update",
    summary="Update flake inputs and managed lock state.",
    description="Update flake inputs, rewrap managed secrets, or refresh the pinned lockfile.",
    options=(*_UPDATE_OPTIONS, _LIST_SECTIONS, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="update",
            summary="Update flake inputs and rewrap SOPS-managed files (default).",
            handler="update",
            options=(*_UPDATE_OPTIONS, _LIST_SECTIONS),
        ),
        Subcommand(
            name="lockfile",
            summary=(
                "Query each available tool for the current version of each pinned "
                "item and write an updated lockfile atomically."
            ),
            handler="lockfile",
            options=_LOCKFILE_OPTIONS,
        ),
    ),
    default_action="update",
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus update`` and return its exit code, never raising."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help:
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        context.export_environment()
        return _dispatch(context.repository_root(), parsed)
    except console.UpdateError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _dispatch(root: Path, parsed: Parsed) -> int:
    """Route the parsed action to the default flake update or the lockfile job."""
    if parsed.command in ((), ("update",)):
        if core_cli.flag(parsed, "list_sections"):
            for name in sections.VALID_SECTIONS:
                sys.stdout.write(f"{name}\n")
            return 0
        return flake.run(root, parsed)
    if parsed.command == ("lockfile",):
        if core_cli.flag(parsed, "list_sections"):
            for name in sections.VALID_SECTIONS:
                sys.stdout.write(f"{name}\n")
            return 0
        return lockfile.run(root, parsed)
    raise RuntimeError(f"unexpected update command {' '.join(parsed.command)}")

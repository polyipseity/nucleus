"""The ``nucleus update`` entry point: dispatch, the two subcommands, and the exit code.

The shell captured the first word as the subcommand, tolerated its absence, and
treated a leading flag as ``update`` so ``nucleus-update --flake`` kept working.
All three survive here, and so does the order of the two usage errors.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus.core.platform_ import Host, current_host
from nucleus_update import console, context, flake, lockfile, usage

"""Public API of this module."""
__all__ = ("main",)


def main(invocation: Invocation) -> int:
    """Run ``nucleus update`` and return its exit code, never raising."""
    try:
        if current_host() == Host.WINDOWS:
            console.error(
                "nucleus update runs on macOS and NixOS; use update.ps1 on Windows"
            )
        context.export_environment()
        return _dispatch(context.repository_root(), invocation.args)
    except console.UpdateError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _dispatch(root: Path, arguments: Sequence[str]) -> int:
    """Route the leading subcommand word, or default an absent one to ``update``."""
    action = arguments[0] if arguments else "update"
    if action in ("-h", "--help", "help"):
        usage.write_update()
        return 0
    if action == "update":
        return flake.run(root, arguments[1:])
    if action == "lockfile":
        return lockfile.run(root, arguments[1:])
    if action.startswith("-"):
        return flake.run(root, arguments)
    console.error_line(f"unsupported subcommand '{action}'")
    usage.write_update(stderr=True)
    return 1

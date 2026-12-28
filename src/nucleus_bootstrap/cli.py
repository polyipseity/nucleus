"""The ``nucleus bootstrap`` entry point: flags, the elevation guard, and dispatch.

The platform flows live beside this entry point, which keeps the ordering, the
usage text, and the exit status that an operator and CI observe.
"""

import ctypes
import os
from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import repo
from nucleus.core.cli import CommandSpec, Option, Parsed, Subcommand, UsageError
from nucleus.core.platform_ import Host, current_host
from nucleus_bootstrap import console, posix, versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The options shared by ``deps`` and the bare bootstrap form."""
_DEPS_OPTIONS = (
    Option(
        long="--with-check-deps",
        short=None,
        dest="with_check_deps",
        takes_value=False,
        help="Also install the check-only dependencies.",
    ),
    Option(
        long="--force-admin",
        short=None,
        dest="force_admin",
        takes_value=False,
        help="Skip the elevated-caller refusal.",
    ),
    Option(
        long="--verbose",
        short=None,
        dest="verbose",
        takes_value=False,
        help="Stream child output while bootstrapping (concise by default).",
    ),
)

"""The implicit help option carried in the completion spec."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""The declarative grammar of ``nucleus bootstrap``."""
COMMAND_SPEC = CommandSpec(
    name="bootstrap",
    summary="Install Nix and base dependencies on a bare machine.",
    description=(
        "Install Nix and converge the pinned bootstrap dependencies. Use deps "
        "alone or apply to hand off to the apply flow."
    ),
    options=(*_DEPS_OPTIONS, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="deps",
            summary="Converge the pinned bootstrap dependencies.",
            handler="deps",
            options=_DEPS_OPTIONS,
        ),
        Subcommand(
            name="apply",
            summary="Converge the pinned dependencies, then run the apply flow.",
            handler="apply",
            passthrough=True,
        ),
    ),
    default_action="deps",
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus bootstrap`` and return its exit code, never raising for a caller mistake."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
        except UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
        if parsed.help or (
            parsed.command == ("apply",) and parsed.args[:1] in (("-h",), ("--help",))
        ):
            return core_cli.write_help(COMMAND_SPEC, parsed.command)
        options = _options(parsed)
        _refuse_elevated(options)
        root = _repository_root()
        pinned = versions.load(
            root / "scripts",
            "windows" if current_host() == Host.WINDOWS else "posix",
        )
        if current_host() == Host.WINDOWS:
            return windows.run(root, options, pinned)
        return posix.run(root, options, pinned)
    except BootstrapError as error:
        if not error.reported and str(error):
            console.write_error(str(error))
        return error.code


def _options(parsed: Parsed) -> Options:
    """Return the bootstrap options ``parsed`` carries."""
    return Options(
        with_check_deps=core_cli.flag(parsed, "with_check_deps"),
        force_admin=core_cli.flag(parsed, "force_admin"),
        apply_arguments=tuple(parsed.args) if parsed.command == ("apply",) else None,
        verbose=core_cli.flag(parsed, "verbose"),
    )


def _refuse_elevated(options: Options) -> None:
    """Refuse an already-elevated caller unless ``--force-admin`` names otherwise.

    WHY: elevation is managed internally when a step needs it, so an elevated
    caller hides whether that step actually needed it. ``--force-admin``
    overrides the guard.
    """
    if options.force_admin:
        return
    if current_host() == Host.WINDOWS:
        if _windows_admin():
            console.error(
                "this script must not be run as Administrator. Run as a regular "
                "user (elevation is managed internally when needed)."
            )
        return
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        console.error(
            "this command must not be run as root. Run as a regular user "
            "(sudo is used internally when needed)."
        )


def _windows_admin() -> bool:
    """Return whether the Windows token is elevated."""
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    return bool(windll.shell32.IsUserAnAdmin())


def _repository_root() -> Path:
    """Return the live checkout, reporting a failure line."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        console.error(str(error))

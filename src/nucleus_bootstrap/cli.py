"""The ``nucleus bootstrap`` entry point: flags, the elevation guard, and dispatch.

The platform flows live beside this entry point, which keeps the ordering, the
usage text, and the exit status that an operator and CI observe.
"""

import ctypes
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus.core import repo
from nucleus.core.platform_ import Host, current_host
from nucleus_bootstrap import console, handoff, posix, versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this module."""
__all__ = ("main",)

"""The usage text this command prints."""
_USAGE = Path(__file__).with_name("usage.txt").read_text(encoding="utf-8")

"""The PowerShell spellings the Windows shim forwards unchanged."""
# WHY: the Windows shim (scripts/bootstrap.ps1) forwards these spellings to
# `nucleus bootstrap` unchanged, so the parser accepts both.
_ALIASES = {
    "-Help": "--help",
    "-WithCheckDeps": "--with-check-deps",
    "-ForceAdmin": "--force-admin",
}


def main(invocation: Invocation) -> int:
    """Run ``nucleus bootstrap`` and return its exit code, never raising for a caller mistake."""
    try:
        options = _parse(invocation.args)
        # WHY help first: an operator reads the usage before deciding whether to
        # run the flow, so an elevated shell must not make it unreachable.
        if options.help:
            sys.stdout.write(_USAGE)
            return 0
        if options.apply_arguments is not None and _apply_help_requested(
            options.apply_arguments
        ):
            return handoff.run(_repository_root(), options.apply_arguments)
        _refuse_elevated(invocation.args)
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


def _refuse_elevated(arguments: Sequence[str]) -> None:
    """Refuse an already-elevated caller unless ``--force-admin`` names otherwise.

    WHY: elevation is managed internally when a step needs it, so an elevated
    caller hides whether that step actually needed it. ``--force-admin``
    overrides the guard.
    """
    if _forced_admin(arguments):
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


def _forced_admin(arguments: Sequence[str]) -> bool:
    """Return whether the caller asked the guard to stand down."""
    if os.environ.get("force_admin") == "true":
        return True
    return any(token in ("--force-admin", "-ForceAdmin") for token in arguments)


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


def _parse(arguments: Sequence[str]) -> Options:
    """Return the flags ``arguments`` carries, reporting an unknown one."""
    with_check_deps = os.environ.get("NUCLEUS_BOOTSTRAP_CHECK_DEPS") == "true"
    force_admin = False
    help_requested = False
    apply_arguments: tuple[str, ...] | None = None
    index = 0
    while index < len(arguments):
        token = _ALIASES.get(arguments[index], arguments[index])
        if token == "apply":
            apply_arguments = tuple(arguments[index + 1 :])
            break
        match token:
            case "-h" | "--help":
                help_requested = True
            case "--with-check-deps":
                with_check_deps = True
            case "--force-admin":
                force_admin = True
            case (
                "--apply"
                | "--no-apply"
                | "--ai-sync"
                | "--no-ai-sync"
                | "--replica-sync"
                | "--no-replica-sync"
                | "--target-user"
                | "--"
            ):
                _reject(arguments[index])
            case _ if token.startswith("--target-user="):
                _reject(arguments[index])
            case _:
                _reject(arguments[index])
        index += 1
    return Options(
        with_check_deps=with_check_deps,
        force_admin=force_admin,
        help=help_requested,
        apply_arguments=apply_arguments,
    )


def _apply_help_requested(arguments: Sequence[str]) -> bool:
    """Return whether the forwarded apply arguments request the shared apply usage.

    The canonical ``--help``/``-h`` forms count on every host. The ``status`` and
    ``health-check`` subcommands belong to ``nucleus_apply``, the POSIX apply
    parser, so Windows counts only the canonical forms, matching
    ``nucleus_windows.entry`` and the PowerShell scanner. The grammar is mirrored
    by the shell scanners ``scripts/bootstrap.sh`` and ``scripts/bootstrap.ps1``,
    and the checkout apply launcher ``scripts/apply.py``.
    """
    if arguments in (("--help",), ("-h",)):
        return True
    if current_host() == Host.WINDOWS:
        return False
    return (
        len(arguments) == 2
        and arguments[0] in ("status", "health-check")
        and arguments[1] in ("--help", "-h")
    )


def _reject(argument: str) -> None:
    """Report one unsupported argument and the usage text.

    WHY status 2: an undeclared flag is a usage error, which every other nucleus
    command reports with 2, so a caller can tell a bad invocation from a failure.
    """
    console.write_error(f"unsupported argument '{argument}'")
    sys.stderr.write(_USAGE)
    raise BootstrapError("", 2, reported=True)

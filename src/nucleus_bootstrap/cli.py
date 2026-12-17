"""The ``nucleus bootstrap`` entry point: flags, the elevation guard, and dispatch.

The shell entry point owned all of this. The platform flows live beside it and
this module keeps the ordering, the usage text, and the exit status, which are
the three things an operator and CI observe.
"""

import ctypes
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus.core import repo
from nucleus.core.platform_ import Host, current_host
from nucleus_bootstrap import console, posix, versions, windows
from nucleus_bootstrap.console import BootstrapError
from nucleus_bootstrap.options import Options

"""Public API of this module."""
__all__ = ("main",)

"""The usage text, byte-identical to the text the shell entry point printed."""
_USAGE = """usage: bootstrap.sh [-h|--help] [--apply|--no-apply] [--ai-sync|--no-ai-sync] [--replica-sync|--no-replica-sync] [--with-check-deps] [--force-admin] [--target-user=<name>] [-- <apply-args>...]
  Installs Nix (if absent) and the Nix-managed bootstrap dependencies. By default installs dependencies only. Pass --with-check-deps to add the check-only dependencies, or --apply to also run the apply flow.
"""

"""The PowerShell spellings the Windows shim forwards unchanged."""
_ALIASES = {
    "-Help": "--help",
    "-Apply": "--apply",
    "-NoApply": "--no-apply",
    "-AISync": "--ai-sync",
    "-NoAISync": "--no-ai-sync",
    "-ReplicaSync": "--replica-sync",
    "-NoReplicaSync": "--no-replica-sync",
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
        _refuse_elevated(invocation.args)
        root = _repository_root()
        pinned = versions.load(root / "scripts" / "bootstrap.env")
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
    caller hides whether that step actually needed it. The shell read only an
    exported ``force_admin`` variable here, which made its own ``--force-admin``
    flag unreachable; the flag now works as its help says.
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
            "this script must not be run as root. Run as a regular user "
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
    """Return the live checkout, reporting the shell's own failure line."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        console.error(str(error))


def _parse(arguments: Sequence[str]) -> Options:
    """Return the flags ``arguments`` carries, reporting an unknown one."""
    apply = os.environ.get("NUCLEUS_APPLY") == "true"
    ai_sync = os.environ.get("NUCLEUS_AI_SYNC", "true") != "false"
    replica_sync = os.environ.get("NUCLEUS_REPLICA_SYNC") == "true"
    target_user = os.environ.get("NUCLEUS_TARGET_USER", "")
    with_check_deps = os.environ.get("NUCLEUS_BOOTSTRAP_CHECK_DEPS") == "true"
    force_admin = False
    help_requested = False
    passthrough: tuple[str, ...] = ()
    index = 0
    while index < len(arguments):
        token = _ALIASES.get(arguments[index], arguments[index])
        match token:
            case "-h" | "--help":
                help_requested = True
            case "--apply":
                apply = True
            case "--no-apply":
                apply = False
            case "--ai-sync":
                ai_sync = True
            case "--no-ai-sync":
                ai_sync = False
            case "--replica-sync":
                replica_sync = True
            case "--no-replica-sync":
                replica_sync = False
            case "--with-check-deps":
                with_check_deps = True
            case "--force-admin":
                force_admin = True
            case "--target-user":
                target_user = _next(arguments, index)
                index += 1
            case _ if token.startswith("--target-user="):
                target_user = token.removeprefix("--target-user=")
                if not target_user:
                    console.error("--target-user requires a non-empty value")
            case "--":
                passthrough = tuple(arguments[index + 1 :])
                break
            case _:
                console.write_error(f"unsupported argument '{arguments[index]}'")
                sys.stderr.write(_USAGE)
                raise BootstrapError("", 1, reported=True)
        index += 1
    return Options(
        apply=apply,
        ai_sync=ai_sync,
        replica_sync=replica_sync,
        target_user=target_user,
        with_check_deps=with_check_deps,
        force_admin=force_admin,
        help=help_requested,
        passthrough=passthrough,
    )


def _next(arguments: Sequence[str], index: int) -> str:
    """Return the value after ``--target-user``, refusing an absent or empty one."""
    if index + 1 >= len(arguments) or not arguments[index + 1]:
        console.error("--target-user requires a non-empty value")
    return arguments[index + 1]

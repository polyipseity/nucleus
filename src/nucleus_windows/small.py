"""The symlink delete-protection ACL pair every Windows symlink sync rests on.

One function denies the invoking user the delete permission on the symlink
itself, and one clears that denial before the link is replaced. Both are one
``icacls`` call with ``/L`` and both report and raise on a refusal, so the pair
is a module of its own rather than a step of the editors or wallpaper sync that
calls it.

``context`` is the command label each reported line carries, and ``dry_run``
reports the operation instead of performing it.
"""

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import output, process, stream
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "SymlinkDeleteProtectionError",
    "remove_delete_protection",
    "set_delete_protection",
)

"""The action the apply gate names."""
_APPLY_ACTION = "Apply symlink delete-protection ACL"

"""The action the clear gate names."""
_CLEAR_ACTION = "Remove symlink delete-protection ACL"


class SymlinkDeleteProtectionError(Exception):
    """An ``icacls`` call on a symlink was refused, leaving the link as it was."""


def set_delete_protection(
    context: str,
    path: Path,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Deny the invoking user the delete permission on the symlink ``path``.

    ``context`` labels the reported line.
    ``dry_run`` reports the operation and changes no ACL.

    A refusal is reported and raised: the link would otherwise be created
    without the protection the caller asked for.
    """
    _change_acl(
        context,
        path,
        action=_APPLY_ACTION,
        arguments=("/deny", f"{_principal()}:(D)"),
        failure=f"could not apply delete-protection ACL to {path}",
        dry_run=dry_run,
        report=report,
        stage=stage,
    )


def remove_delete_protection(
    context: str,
    path: Path,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Clear the delete-permission denial on the symlink ``path``.

    A link that is about to be replaced has to be deletable first, so this is the
    inverse of :func:`set_delete_protection` and is called before the update. A
    refusal is reported and raised, since the replacement would then fail on the
    link it could not remove.
    """
    _change_acl(
        context,
        path,
        action=_CLEAR_ACTION,
        arguments=("/remove:d", _principal()),
        failure=f"could not clear delete-protection ACL from {path} before update",
        dry_run=dry_run,
        report=report,
        stage=stage,
    )


def _change_acl(
    context: str,
    path: Path,
    *,
    action: str,
    arguments: Sequence[str],
    failure: str,
    dry_run: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Apply one ``icacls`` change to the link ``path``, or report it when gated.

    WHY: ``icacls`` with ``/L`` and a deny or a remove entry is an operation on a
    link's own security descriptor. Only Windows has that security model, so a
    host without it performs nothing here rather than inventing a privilege it
    does not have.
    """
    if dry_run:
        _report(path, action)
        return
    if sys.platform != "win32":
        return
    completed = stream.run(
        (process.executable("icacls"), str(path), "/L", *arguments),
        display=stream.Display.LIVE,
        label=context,
        check=False,
        report=report,
        stage=stage,
    )
    if completed.ok:
        return
    # WHY both streams: the message reports the full failure text, so stdout
    # and stderr are collected together.
    message = f"{failure} : {completed.stdout}{completed.stderr}"
    _emit(context, message, Level.ERROR)
    raise SymlinkDeleteProtectionError(message)


def _principal() -> str:
    """Return the invoking user as ``icacls`` names it, ``DOMAIN\\user``.

    Both variables are interpolated unconditionally, so an unset variable
    leaves the leading backslash rather than dropping it.
    """
    return f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"


def _report(path: Path, action: str) -> None:
    """Report the planned operation line and skip the change."""
    print(f'What if: Performing the operation "{action}" on target "{path}".')


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

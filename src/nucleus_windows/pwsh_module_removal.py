"""Removing a PowerShell module copy that shadows a lockfile pin.

These are the four removal helpers of
``src/platforms/Windows/modules/setup/Invoke-PowerShellModuleSetup.ps1``: resolve
the per-user module directory PowerShellGet writes a pin to, make an
image-owned tree deletable, clear the read-only attribute that an ACL grant does
not, and state what provably blocked a delete that still failed. The convergence
function that calls them is a later port, so nothing here decides when a copy is
a target.

PowerShellGet derives the CurrentUser directory from the Documents folder and
the PowerShell edition and never from ``$env:PSModulePath``, so the resolver
mirrors that computation instead of reading the module path. Deleting a copy
outside that directory takes ownership and grants this account full control,
because an image-owned tree denies ``Remove-Item`` even to an elevated
administrator.

Each Windows-only side effect -- the ownership and ACL change, the attribute
clear, and the exclusive-open probe -- sits behind its own function, so a host
without that security model performs nothing instead of inventing it.
"""

import ctypes
import os
import re
import stat
import sys
from pathlib import Path, PureWindowsPath

from nucleus.core import output, process
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "PwshModuleRemovalError",
    "clear_module_tree_read_only_attribute",
    "current_user_module_path",
    "enable_module_tree_removal",
    "get_module_removal_diagnosis",
)

"""The command label every reported line carries, as the original's command name did."""
_COMMAND = "Invoke-PowerShellModuleSetup"

"""The leaf directory Windows PowerShell 5.1 uses below the Documents folder."""
_DESKTOP_ROOT = "WindowsPowerShell"

"""The leaf directory PowerShell 7 uses below the Documents folder."""
_CORE_ROOT = "PowerShell"

"""The directory inside the edition root that holds the modules."""
_MODULES = "Modules"

"""The edition whose leaf is :data:`_DESKTOP_ROOT`; every other edition is Core."""
_DESKTOP_EDITION = "Desktop"

"""The first single-quoted span of a failure message, which names the blocking file."""
_QUOTED = re.compile(r"'([^']*)'")

"""``CSIDL_MYDOCUMENTS``, the shell folder ``GetFolderPath('MyDocuments')`` reads."""
_CSIDL_MYDOCUMENTS = 5

"""The buffer size ``SHGetFolderPathW`` fills, which is the classic path limit."""
_MAX_PATH = 260


class PwshModuleRemovalError(Exception):
    """A removal helper that cannot complete what its caller asked for."""


def current_user_module_path(
    documents_root: str | None = None,
    power_shell_edition: str | None = None,
) -> str:
    """Return the per-user module directory a CurrentUser install writes to.

    ``documents_root`` and ``power_shell_edition`` default to the running
    account's and the running session's. The edition decides the leaf directory,
    and both editions are reachable because the Windows apply can be run by hand
    under either.

    A blank Documents folder falls back to the profile root rather than failing,
    mirroring PowerShellGet's own fallback: a prediction that disagrees with the
    installer is the same defect in a different place. Only a host with neither
    raises, naming the edition it resolved.
    """
    if documents_root is None or not documents_root.strip():
        documents_root = _documents_folder()
    if power_shell_edition is None or not power_shell_edition.strip():
        power_shell_edition = _power_shell_edition()

    # WHY the edition rather than the installer's path shape: the edition is the
    # only value the two supported sessions differ on.
    if power_shell_edition == _DESKTOP_EDITION:
        root_name = _DESKTOP_ROOT
        profile_root = os.environ.get("USERPROFILE", "")
    else:
        root_name = _CORE_ROOT
        profile_root = os.environ.get("HOME", "")

    # WHY the guard inside the branch: the profile root is only consulted when
    # the Documents folder is unavailable, so a host that resolved Documents
    # never depends on it.
    if not documents_root.strip():
        if not profile_root.strip():
            raise PwshModuleRemovalError(
                "Get-CurrentUserModulePath: neither the Documents folder nor the "
                "user profile root resolved, so the CurrentUser module path is "
                f"unknown. PowerShellEdition='{power_shell_edition}'"
            )
        power_shell_root = PureWindowsPath(profile_root, "Documents", root_name)
    else:
        power_shell_root = PureWindowsPath(documents_root, root_name)
    return str(power_shell_root / _MODULES)


def enable_module_tree_removal(path: Path) -> None:
    """Make the module tree at ``path`` actually deletable.

    A copy found outside the per-user module path was put there by the OS image
    or by another administrator, and may be owned by TrustedInstaller, which
    denies ``Remove-Item`` even to an elevated administrator. Only call this for
    a tree this repository is removing on purpose: granting full control is a
    real permission change, not a cleanup step.

    A failed take-ownership or grant reports on stderr and raises, as the
    original's ``Write-NucleusError`` followed by a bare ``throw`` did.
    """
    # WHY: ownership and ACLs are a Windows security model, so a host without it
    # performs nothing rather than spawning a tool it does not have. This path is
    # Windows-only and is therefore unexercised off Windows.
    if sys.platform != "win32":
        return

    # WHY this principal: it is the account doing the delete. The original built
    # it by interpolation, so an unset variable leaves the leading backslash.
    principal = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"

    # WHY /A: hand ownership to the Administrators group, which an elevated
    # activation belongs to, rather than to the interactive user, which may be a
    # different account on a shared host.
    taken = process.run(
        (process.executable("takeown"), "/F", str(path), "/A", "/R", "/D", "Y"),
        check=False,
    )
    if not taken.ok:
        message = f"could not take ownership of {path} : {taken.stdout}{taken.stderr}"
        _emit(message, Level.ERROR)
        raise PwshModuleRemovalError(message)

    # WHY (OI)(CI) and /T: a module is consumed through the files inside its
    # directory, so a grant on the directory entry alone still leaves the
    # contents undeletable.
    granted = process.run(
        (
            process.executable("icacls"),
            str(path),
            "/grant",
            f"{principal}:(OI)(CI)F",
            "/T",
        ),
        check=False,
    )
    if not granted.ok:
        message = (
            f"could not grant delete access to {path} : "
            f"{granted.stdout}{granted.stderr}"
        )
        _emit(message, Level.ERROR)
        raise PwshModuleRemovalError(message)


def clear_module_tree_read_only_attribute(path: Path) -> None:
    """Clear the read-only attribute across the module tree at ``path``.

    Taking ownership and granting full control does not clear a read-only
    attribute an image-owned tree carries, and the delete then reports the same
    "Access to the path ... is denied" a permission problem would, with nothing
    to tell the two apart. Clearing is idempotent, so a tree that never had the
    attribute costs one native call and changes nothing.

    A nonzero exit is reported as a warning and does not raise: the delete may
    still succeed, and a delete that fails is reported against the copy it was
    about.
    """
    # WHY: the read-only attribute is a Windows file attribute, so a host without
    # it performs nothing instead of spawning a tool it does not have.
    if sys.platform != "win32":
        return

    # WHY /S /D: the attribute is on the files inside the tree rather than on the
    # directory entry, so clearing the directory alone leaves the delete denied.
    cleared = process.run(
        (process.executable("attrib"), "-R", str(path), "/S", "/D"),
        check=False,
    )
    if not cleared.ok:
        _emit(
            f"could not clear the read-only attribute on {path} : "
            f"{cleared.stdout}{cleared.stderr}",
            Level.WARNING,
        )


def get_module_removal_diagnosis(path: Path, failure: str) -> str:
    """Return one sentence stating what provably blocked removing ``path``.

    A denied removal names neither the read-only attribute nor the process
    holding the file, and a guess between the two sends the reader after the
    wrong one. Both are checked cheaply and only what was established is
    reported; anything else is reported as unknown. The first single-quoted span
    of ``failure`` is read as the blocking file, which is how both the .NET and
    the PowerShell access errors name it.
    """
    findings: list[str] = []
    cause_found = False

    if path.exists():
        attribute_finding = ""
        try:
            mode = path.stat().st_mode
        except OSError as error:
            attribute_finding = f"the directory attributes could not be read ({error})"
        else:
            if not (mode & stat.S_IWUSR):
                attribute_finding = (
                    "the directory still carries the read-only attribute "
                    f"({_attributes_text(mode)})"
                )
                cause_found = True
        if attribute_finding:
            findings.append(attribute_finding)
    else:
        findings.append(
            "the directory is already gone, so the delete stopped part way "
            "through the tree"
        )

    quoted = _QUOTED.search(failure)
    blocking_file = "" if quoted is None else quoted.group(1)

    # WHY an exclusive open rather than a process walk: opening with no sharing
    # is one call and answers the only question that matters, which is whether
    # something holds the file. Walking process modules is slow, needs elevation
    # per process, and is denied for most of them anyway.
    if blocking_file and Path(blocking_file).exists():
        handle_finding = ""
        try:
            with Path(blocking_file).open("r+b"):
                pass
        # WHY this order: the sharing-violation catch is the ``OSError`` base, and
        # Python, unlike the original, makes the missing-file, missing-directory,
        # and refused-write errors subclasses of it, so each is named first.
        except FileNotFoundError:
            handle_finding = (
                "the file the error named is no longer there, so the delete "
                "stopped part way through the tree"
            )
        except NotADirectoryError:
            handle_finding = (
                "the directory the error named is no longer there, so the delete "
                "stopped part way through the tree"
            )
        except PermissionError:
            # WHY it names both and picks neither: a write open is refused by an
            # ACL and by a surviving read-only attribute alike, and the open
            # cannot tell the two apart, so the refusal is what gets reported.
            handle_finding = (
                "write access to the file was refused, which may come from an ACL "
                "or a surviving read-only attribute"
            )
            cause_found = True
        except IsADirectoryError as error:
            handle_finding = f"the file could not be probed ({error})"
        except OSError:
            handle_finding = "another process holds an open handle on it"
            cause_found = True
        else:
            handle_finding = "nothing holds the file open exclusively"
        findings.append(handle_finding)

    if not cause_found:
        findings.append("no cause could be established on this host")
    return "; ".join(findings)


def _attributes_text(mode: int) -> str:
    """Spell one ``stat`` mode the way ``FileAttributes.ToString`` spells it."""
    attributes: list[str] = []
    if not (mode & stat.S_IWUSR):
        attributes.append("ReadOnly")
    attributes.append("Directory" if stat.S_ISDIR(mode) else "Archive")
    return ", ".join(attributes)


def _documents_folder() -> str:
    """Return the running account's Documents folder, or ``""`` when it has none.

    WHY: the shell resolves the folder, so a redirected or OneDrive-backed
    profile is answered the way PowerShellGet answers it, and a locked-down or
    headless profile answers an empty string the way the original's ``catch``
    did. The call is a shell API only Windows has, so this path is unexercised
    off Windows.
    """
    if sys.platform != "win32":
        return ""
    windll = getattr(ctypes, "windll")
    buffer = ctypes.create_unicode_buffer(_MAX_PATH)
    try:
        windll.shell32.SHGetFolderPathW(None, _CSIDL_MYDOCUMENTS, None, 0, buffer)
    except OSError:
        return ""
    return buffer.value


def _power_shell_edition() -> str:
    """Return the running PowerShell session's ``PSEdition``, or ``""``.

    WHY: the edition is a property of the PowerShell session that ran
    ``$PSVersionTable``, and this process has no session to ask. The original
    tolerated an empty value the way it tolerates an empty Documents folder, so
    an unresolved edition selects the PowerShell 7 leaf, which is the session the
    Windows apply runs under; a caller that knows the edition -- a 5.1 run, say
    -- passes it in instead.
    """
    return ""


def _emit(message: str, level: Level | None) -> None:
    """Write one console line for the command the original reported under."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

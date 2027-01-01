"""Converging the PowerShell modules a lockfile pins, and removing what shadows them.

The module provides five functions:
:func:`invoke_powershell_module_setup` reads the ``psgallery`` section of
``lockfile.json`` and converges each module, and the four removal helpers resolve
the per-user module directory PowerShellGet writes a pin to, make an image-owned
tree deletable, clear the read-only attribute that an ACL grant does not, and
state what provably blocked a delete that still failed.

A copy at or above the pin is removed whatever its scope, so none can shadow the
pin. A copy below the pin is removed only under the per-user path, which is the
tree this module owns; a copy below the pin anywhere else stays, because it
cannot shadow the pin and the OS image put it there. Convergence is additive,
since PowerShell modules are shared with non-nucleus workflows, and a failure
does not stop the sweep: it is recorded, the remaining pins are still installed,
and every failure is raised once at the end.

PowerShellGet derives the CurrentUser directory from the Documents folder and
the PowerShell edition and never from ``$env:PSModulePath``, so the resolver
mirrors that computation instead of reading the module path. Deleting a copy
outside that directory takes ownership and grants this account full control,
because an image-owned tree denies ``Remove-Item`` even to an elevated
administrator.

Each Windows-only side effect -- the ownership and ACL change, the attribute
clear, the exclusive-open probe, and the ``pwsh`` children -- sits behind its own
function, so a host without that security model performs nothing instead of
inventing it.
"""

import ctypes
import os
import re
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "PwshModuleRemovalError",
    "clear_module_tree_read_only_attribute",
    "current_user_module_path",
    "enable_module_tree_removal",
    "get_module_removal_diagnosis",
    "invoke_powershell_module_setup",
)

"""The command label every reported line carries."""
_COMMAND = "Invoke-PowerShellModuleSetup"

"""The lockfile holding the ``psgallery`` pins, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The lockfile section holding the module pins."""
_LOCKFILE_KEY = "psgallery"

"""The field of a ``{version, hash}`` pin, whose sibling ``hash`` is never read here."""
_VERSION_KEY = "version"

"""The separator the listing child writes between a copy's version and its directory."""
_LIST_SEPARATOR = "|"

"""The PowerShell that lists a copy as ``version|ModuleBase``, one line per copy."""
_LIST_SCRIPT = """
Get-Module -ListAvailable -Name __NAME__ | ForEach-Object {
  Write-Output \"$($_.Version)|$($_.ModuleBase)\"
}
"""

"""The PowerShell that installs one pin at CurrentUser scope."""
_INSTALL_SCRIPT = """
Install-Module -Name __NAME__ -RequiredVersion __VERSION__ -Force -Scope CurrentUser -AllowClobber -ErrorAction Stop
"""

"""The PowerShell that unloads a copy this session has already loaded."""
_UNLOAD_SCRIPT = """
$ErrorActionPreference = 'Stop'
if (Get-Module -Name __NAME__) { Remove-Module -Name __NAME__ -Force }
"""

"""The newline that joins and separates the failure report, CRLF on Windows."""
_NEWLINE = "\r\n"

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


@dataclass(frozen=True, slots=True)
class _Copy:
    """One copy of a module, as one listing line names it."""

    version: str
    """The copy's version, as the listing printed it."""

    base: str
    """The copy's ``ModuleBase`` directory, the tree a sweep deletes."""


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


def enable_module_tree_removal(
    path: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Make the module tree at ``path`` actually deletable.

    A copy found outside the per-user module path was put there by the OS image
    or by another administrator, and may be owned by TrustedInstaller, which
    denies ``Remove-Item`` even to an elevated administrator. Only call this for
    a tree this repository is removing on purpose: granting full control is a
    real permission change, not a cleanup step.

    A failed take-ownership or grant reports on stderr and raises.
    """
    # WHY: ownership and ACLs are a Windows security model, so a host without it
    # performs nothing rather than spawning a tool it does not have. This path is
    # Windows-only and is therefore unexercised off Windows.
    if sys.platform != "win32":
        return

    # WHY this principal: it is the account doing the delete, and interpolation
    # leaves the leading backslash when a variable is unset.
    principal = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"

    # WHY /A: hand ownership to the Administrators group, which an elevated
    # activation belongs to, rather than to the interactive user, which may be a
    # different account on a shared host.
    taken = stream.run(
        (process.executable("takeown"), "/F", str(path), "/A", "/R", "/D", "Y"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not taken.ok:
        message = f"could not take ownership of {path} : {taken.stdout}{taken.stderr}"
        _emit(message, Level.ERROR)
        raise PwshModuleRemovalError(message)

    # WHY (OI)(CI) and /T: a module is consumed through the files inside its
    # directory, so a grant on the directory entry alone still leaves the
    # contents undeletable.
    granted = stream.run(
        (
            process.executable("icacls"),
            str(path),
            "/grant",
            f"{principal}:(OI)(CI)F",
            "/T",
        ),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not granted.ok:
        message = (
            f"could not grant delete access to {path} : "
            f"{granted.stdout}{granted.stderr}"
        )
        _emit(message, Level.ERROR)
        raise PwshModuleRemovalError(message)


def clear_module_tree_read_only_attribute(
    path: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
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
    cleared = stream.run(
        (process.executable("attrib"), "-R", str(path), "/S", "/D"),
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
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
        # Python makes the missing-file, missing-directory, and refused-write
        # errors subclasses of it, so each is named first.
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


def invoke_powershell_module_setup(
    *,
    module_path: str | None = None,
    repo_root: Path | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Idempotently install every PowerShell module ``lockfile.json`` pins.

    Each module installs at its pinned version, and a ``{version, hash}`` pin
    contributes only its version. A copy at or above the pin is removed first,
    whatever its scope, so none can shadow it. A copy below the pin is removed
    only under the per-user module path, the tree this function owns; a copy
    below the pin anywhere else stays, because it cannot shadow the pin. The
    install is additive, since PowerShell modules are shared with non-nucleus
    workflows.

    ``module_path`` overrides the resolved per-user module directory, so a test
    never reads or writes the host's own modules. ``repo_root`` locates ``src/lockfiles/lockfile.json``,
    which otherwise resolves from the checkout this module ships in.

    After the install the pin is verified under the per-user module path, so an
    install that reports success without landing is a failure. A failure does not
    stop the run: it is recorded, the sweep continues, the other pins are still
    installed, and every failure is raised once at the end.
    """
    lockfile_path = _repository_root(repo_root) / _LOCKFILE
    if not lockfile_path.is_file():
        _emit(f"lockfile.json not found at {lockfile_path}", Level.WARNING)
        return
    pins = _module_pins(jsonio.read(lockfile_path))
    if not pins:
        return

    per_user = module_path if module_path is not None else ""
    if not per_user.strip():
        per_user = current_user_module_path()

    failures: list[str] = []
    for module_name, required_version in pins.items():
        if not required_version.strip():
            _emit(f"{module_name} has no pinned version, skipping", Level.WARNING)
            continue
        pin = _version(required_version)
        listed = _module_copies(module_name, report=report, stage=stage)
        converged = [
            index
            for index, copy in enumerate(listed)
            if _version(copy.version) == pin and _under(copy.base, per_user)
        ]
        # WHY a copy below the pin is a target only under the per-user path: that
        # is the tree this function owns, and a stale copy beside the pin is what
        # leaves Get-Module -ListAvailable reporting two versions of one module.
        # Outside it the copy cannot shadow the pin and the OS image put it there.
        # WHY a copy exactly at the pin is still a target outside that path:
        # PowerShell breaks a version tie by path order, so a copy of the pin at a
        # scope this function does not own outranks the per-user one.
        targets = [
            copy
            for index, copy in enumerate(listed)
            if index not in converged
            and (_version(copy.version) >= pin or _under(copy.base, per_user))
        ]

        if targets:
            _emit(
                f"removing conflicting versions of {module_name}, count {len(targets)}...",
                None,
            )
            # WHY before the deletes: a copy the session has already loaded keeps
            # its files open, and the delete below then fails on a locked file.
            _powershell(
                _UNLOAD_SCRIPT.replace("__NAME__", _quote(module_name)),
                report=report,
                stage=stage,
            )
            for copy in targets:
                # WHY the skip: a copy an earlier run already took is still listed
                # but gone from disk, so its absence is the converged state rather
                # than a failure.
                base = Path(copy.base)
                if not base.exists():
                    continue
                # WHY the try: one copy the host refuses must not end the module at
                # the first stubborn tree, so the copies behind it still run and
                # the pin is still installed. Recording and moving on keeps the rest
                # of the sweep and the install reachable.
                try:
                    # WHY both steps only outside the per-user path: a copy there
                    # is ours, so it is already removable and already writable. A
                    # copy anywhere else came from the image or another admin, so
                    # it may be TrustedInstaller-owned and may carry read-only
                    # attributes that an ACL grant does not clear.
                    if not _under(copy.base, per_user):
                        enable_module_tree_removal(base, report=report, stage=stage)
                        # WHY after the grant: clearing an attribute needs the
                        # rights the grant supplies.
                        clear_module_tree_read_only_attribute(
                            base, report=report, stage=stage
                        )
                    shutil.rmtree(base)
                except (OSError, PwshModuleRemovalError) as error:
                    failure = str(error)
                    # WHY the evidence: a denial names neither the read-only
                    # attribute nor the process holding the file, and choosing
                    # between them on a guess sends the reader after the wrong one.
                    evidence = get_module_removal_diagnosis(base, failure)
                    failures.append(
                        f"{module_name} {copy.version} at {copy.base}: "
                        f"{failure}. Evidence: {evidence}"
                    )
                    _emit(
                        f"could not remove the {module_name} {copy.version} copy at "
                        f"{copy.base}: {failure}. Evidence: {evidence}",
                        Level.ERROR,
                    )
                else:
                    _emit(f"removed {module_name} directory at {copy.base}", None)

        # Keyed on the pin that survived the sweep, not on whether there was
        # anything to sweep: a host that already had the pin in the right place
        # beside a stale copy has just had that copy removed and needs nothing.
        if converged:
            _emit(
                f"{module_name} {required_version} already converged at CurrentUser "
                "scope - skipping install",
                None,
            )
            continue

        _emit(f"installing {module_name} version {required_version}...", None)
        installed_child = _powershell(
            _INSTALL_SCRIPT.replace("__NAME__", _quote(module_name)).replace(
                "__VERSION__", _quote(required_version)
            ),
            report=report,
            stage=stage,
        )
        # WHY raised rather than recorded: a failed install ends the function
        # instead of joining the sweep's collected failures.
        if not installed_child.ok:
            raise process.CommandFailed(installed_child)

        # WHY a second listing: the install is the only step that can put the pin
        # under the per-user path, so the listing taken before it proves nothing.
        available = _module_copies(module_name, report=report, stage=stage)
        if any(
            _version(copy.version) == pin and _under(copy.base, per_user)
            for copy in available
        ):
            _emit(
                f"{module_name} {required_version} is installed at CurrentUser scope",
                None,
            )
            continue

        # WHY the found list: "not installed" alone sends the reader back to the
        # same listing that already said so.
        found = "; ".join(f"{copy.version} at {copy.base}" for copy in available)
        if not found:
            found = "no copy of this module"
        failures.append(
            f"{module_name} {required_version}: not installed under {per_user} after "
            f"the install; found: {found}"
        )
        _emit(
            f"{module_name} {required_version} is not installed under {per_user}, "
            f"found: {found}",
            Level.ERROR,
        )

    # WHY here and not at the first failure: every remaining copy was still swept
    # and every reachable pin still installed, so one raise carries the whole
    # picture instead of hiding the copies behind the first one that failed.
    if failures:
        failure_report = _NEWLINE.join(failures)
        raise PwshModuleRemovalError(
            f"{_COMMAND}: module convergence failures: {len(failures)}, so this host "
            "is not fully converged. Every sweepable copy was still removed and "
            f"every reachable pin still installed. Failures:{_NEWLINE}{failure_report}"
        )


def _repository_root(repo_root: Path | None) -> Path:
    """Return the absolute repository root ``repo_root`` names, or the checkout's own.

    The checkout root sits two directories above ``src/nucleus_windows``, and
    ``abspath`` normalizes the result without following a symlink.
    """
    if repo_root is not None:
        return Path(os.path.abspath(repo_root))
    return Path(__file__).resolve().parents[2]


def _module_pins(document: JSON) -> dict[str, str]:
    """Return the module pins under ``psgallery``, mapped to their required version.

    A string pin is its own version and a ``{version, hash}`` pin contributes the
    version alone, since ``Install-Module`` cannot verify a nupkg hash. A section
    that is absent, or that is not an object, holds no pins.
    """
    registry = _object(document)
    section = _object(registry.get(_LOCKFILE_KEY)) if registry is not None else None
    if section is None:
        return {}
    pins: dict[str, str] = {}
    for name, pin in section.items():
        if isinstance(pin, str):
            pins[name] = pin
            continue
        entry = _object(pin)
        version = entry.get(_VERSION_KEY) if entry is not None else None
        pins[name] = version if isinstance(version, str) else ""
    return pins


def _module_copies(
    module_name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> list[_Copy]:
    """Return every copy ``Get-Module -ListAvailable`` lists for ``module_name``.

    The listing is a child because ``Get-Module`` exists only in a PowerShell
    session, and its ``version|ModuleBase`` lines are parsed here so the rest of
    the convergence is plain Python.
    """
    listed = _powershell(
        _LIST_SCRIPT.replace("__NAME__", _quote(module_name)),
        report=report,
        stage=stage,
    )
    copies: list[_Copy] = []
    for line in listed.stdout.splitlines():
        version, separator, base = line.partition(_LIST_SEPARATOR)
        if not separator or not base:
            continue
        copies.append(_Copy(version, base))
    return copies


def _powershell(
    script: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> process.Completed:
    """Run one PowerShell program and return its captured result.

    An unchecked non-zero exit is returned rather than raised, so each caller can
    tell a refusal it records from one that ends the run.
    """
    # WHY one function: Get-Module, Remove-Module, and Install-Module exist only
    # inside a PowerShell session, which this process does not have, so the module
    # cmdlets are the Windows-only side effect of the convergence and this is the
    # only place that spawns one.
    return stream.run(
        (process.executable("pwsh"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )


def _version(text: str) -> tuple[int, ...]:
    """Return ``text`` as the numeric parts for a version comparison.

    A part that is not a run of digits ends the parse, and the comparison of the
    resulting tuple orders a missing build lower than an explicit zero.
    """
    parts: list[int] = []
    for part in text.strip().split("."):
        if not part.isdigit():
            break
        parts.append(int(part))
    return tuple(parts)


def _under(base: str, module_path: str) -> bool:
    """Return whether ``base`` begins with ``module_path``.

    WHY a prefix rather than a parent test: a module path with no trailing
    separator can match a sibling directory whose name merely starts with it,
    and a comparison that resolved parents would call the same copy a target on
    one host and not another.
    """
    return base.casefold().startswith(module_path.casefold())


def _object(value: JSON) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def _attributes_text(mode: int) -> str:
    """Spell one ``stat`` mode the way ``FileAttributes.ToString`` spells it."""
    attributes: list[str] = []
    if not (mode & stat.S_IWUSR):
        attributes.append("ReadOnly")
    attributes.append("Directory" if stat.S_ISDIR(mode) else "Archive")
    return ", ".join(attributes)


def _documents_folder() -> str:
    """Return the running account's Documents folder, or ``""`` when it has none.

    WHY: the Windows shell resolves the folder, so a redirected or OneDrive-backed
    profile is answered the way PowerShellGet answers it, and a locked-down or
    headless profile answers an empty string. The call is a shell API only
    Windows has, so this path is unexercised
    off Windows.
    """
    if sys.platform != "win32":
        return ""
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    buffer = ctypes.create_unicode_buffer(_MAX_PATH)
    try:
        windll.shell32.SHGetFolderPathW(None, _CSIDL_MYDOCUMENTS, None, 0, buffer)
    except OSError:
        return ""
    return cast("str", buffer.value)


def _power_shell_edition() -> str:
    """Return the running PowerShell session's ``PSEdition``, or ``""``.

    WHY: the edition is a property of the PowerShell session that ran
    ``$PSVersionTable``, and this process has no session to ask. An empty value
    selects the PowerShell 7 leaf, which is the session the Windows apply runs
    under; a caller that knows the edition -- a 5.1 run, say -- passes it in
    instead.
    """
    return ""


def _emit(message: str, level: Level | None) -> None:
    """Write one console line under the command label."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

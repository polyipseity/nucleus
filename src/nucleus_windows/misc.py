"""Four residual Windows apply helpers that belong to no larger module.

The archiving check is a post-DSC health check: it reports on stderr and repairs
nothing. The SCM pair creates or updates a managed service and removes it, gated
by ``dry_run``, which reports each step instead of performing it. The hub is the
per-user ``~/.nucleus`` directory whose ``user`` and ``system`` entries link to
the two
nucleus roots. The key spec is the Windows half of
``envLib.mkSecretArgsForConsumer``: the catalog entries whose consumers include
litellm, selected from the same ``env-secrets.json`` the Nix side derives from.

Each Windows-only side effect -- the SCM and ``sc.exe`` children, the junction
creation, and the 7-Zip probe -- sits behind its own function, so a host without
that machinery performs nothing instead of inventing it.
"""

import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "KeySpec",
    "MiscError",
    "check_archiving_stack",
    "create_hub",
    "litellm_key_specs",
    "remove_nucleus_service",
    "service_exists",
    "set_nucleus_service",
)

"""The command label the archiving-stack lines carry."""
_ARCHIVING_COMMAND = "archiving-stack"

"""The 7-Zip command-line program whose presence in PATH the check probes."""
_SEVEN_ZIP = "7z.exe"

"""The 7-Zip application directory below ``%ProgramFiles%``."""
_SEVEN_ZIP_APP = "7-Zip"

"""The command label the hub line carries."""
_HUB_COMMAND = "New-NucleusHub"

"""The USER and SYSTEM root directory name below ``%LOCALAPPDATA%`` and ``%ProgramData%``."""
_ROOT_NAME = "nucleus"

"""The hub directory's name below a user's home directory."""
_HUB_NAME = ".nucleus"

"""The hub entries that link to the USER root and then to the SYSTEM root."""
_HUB_LINKS = ("user", "system")

"""The consumer name the catalog filter selects, casefolded for the comparison."""
_LITELLM = "litellm"

"""The catalog key holding the secret entries."""
_SECRETS_KEY = "secrets"

"""The catalog field naming one secret."""
_NAME_FIELD = "name"

"""The catalog field naming the environment variable a secret is exported as."""
_ENV_VAR_FIELD = "envVar"

"""The catalog field listing the consumers of one secret."""
_CONSUMERS_FIELD = "consumers"

"""The PowerShell that reports one service's SCM status, or an empty line when it is absent."""
_SERVICE_STATUS_SCRIPT = """
$service = Get-Service -Name __NAME__ -ErrorAction SilentlyContinue
if ($null -eq $service) { '' } else { [string]$service.Status }
"""

"""The PowerShell that starts one service."""
_START_SCRIPT = "Start-Service -Name __NAME__"

"""The PowerShell that stops one service, ending its dependents too."""
_STOP_SCRIPT = "Stop-Service -Name __NAME__ -Force"


class MiscError(RuntimeError):
    """A Windows helper that cannot complete what its caller asked for."""


@dataclass(frozen=True, slots=True)
class KeySpec:
    """One env-secrets catalog entry the LiteLLM gateway consumes."""

    name: str
    """The catalog's secret name, which also names the key file."""

    env_var: str
    """The environment variable the gateway reads the key from."""


def check_archiving_stack(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether the 7-Zip CLI and application are both usable.

    Every miss reports on stderr and clears the result, so the apply ends with
    the warnings visible instead of failing. The CLI counts when it is in PATH
    and only a failure to spawn it reports: ``--help``'s exit status is
    discarded and only the execution error is caught. The
    application check is the ``7-Zip`` directory's existence alone, never the
    executable inside it.
    """
    healthy = True

    seven_zip = shutil.which(_SEVEN_ZIP)
    if seven_zip is None:
        _emit(
            f"warning — {_SEVEN_ZIP} not found in PATH; archive extraction may fail.",
            Level.ERROR,
            command=_ARCHIVING_COMMAND,
        )
        healthy = False
    else:
        failure = _seven_zip_help(seven_zip, report=report, stage=stage)
        if failure is not None:
            _emit(
                f"warning — {_SEVEN_ZIP} exists but --help failed: {failure}",
                Level.ERROR,
                command=_ARCHIVING_COMMAND,
            )
            healthy = False

    program_files = _program_files()
    if not (program_files / _SEVEN_ZIP_APP).exists():
        _emit(
            f"warning — 7-Zip not found in {program_files}; "
            "GUI archive handler may be unavailable.",
            Level.ERROR,
            command=_ARCHIVING_COMMAND,
        )
        healthy = False

    if not healthy:
        _emit(
            "archiving stack health check completed with warnings. See messages above.",
            Level.ERROR,
            command=_ARCHIVING_COMMAND,
        )
    return healthy


def _seven_zip_help(
    seven_zip: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str | None:
    """Return the failure text of ``seven_zip --help``, or ``None`` when it ran.

    WHY one function: this spawns the 7-Zip command line, which exists on a
    Windows host alone, so the probe stays here and a host without it reports
    the missing CLI instead.
    """
    try:
        stream.run(
            (seven_zip, "--help"),
            display=stream.Display.LIVE,
            label=_ARCHIVING_COMMAND,
            out=sys.stderr,
            err=sys.stderr,
            check=False,
            report=report,
            stage=stage,
        )
    except OSError as error:
        return str(error)
    return None


def _program_files() -> Path:
    """Return ``%ProgramFiles%``, raising when it is unset.

    A null or blank value raises, since a relative path would name the working
    directory's ``7-Zip`` instead of the installed application.
    """
    value = os.environ.get("ProgramFiles", "")
    if not value.strip():
        raise MiscError("Cannot bind argument to parameter 'Path' because it is null.")
    return Path(value)


def set_nucleus_service(
    name: str,
    binary_path: str,
    display_name: str,
    description: str = "",
    start_type: Literal["Automatic", "Manual", "Disabled"] = "Automatic",
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create or update the managed service ``name`` and start it.

    An absent service is created with ``display_name`` and, when ``description``
    is given, with it; a present one is stopped unless it is already stopped,
    then reconfigured. A reconfiguration never rewrites the display name or the
    description: the two are creation-time values here, so renaming a service
    means removing it.

    ``dry_run`` reports each gated step instead of performing it.
    """
    status = _service_status(name, report=report, stage=stage)
    if status is None:
        if dry_run:
            _report(name, "Create service")
        else:
            _sc(
                "create",
                name,
                "binPath=",
                binary_path,
                "start=",
                start_type,
                "DisplayName=",
                display_name,
                report=report,
                stage=stage,
            )
            if description:
                _sc("description", name, description, report=report, stage=stage)
    elif dry_run:
        _report(name, "Update service")
    else:
        if status != "Stopped":
            _change_service_state(name, starting=False, report=report, stage=stage)
        _sc(
            "config",
            name,
            "binPath=",
            binary_path,
            "start=",
            start_type,
            report=report,
            stage=stage,
        )

    if dry_run:
        _report(name, "Start service")
    else:
        _change_service_state(name, starting=True, report=report, stage=stage)


def remove_nucleus_service(
    name: str,
    *,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Stop and delete the managed service ``name`` when it exists.

    An absent service is left alone silently. ``dry_run`` reports the removal and
    neither stops nor deletes.
    """
    status = _service_status(name, report=report, stage=stage)
    if status is None:
        return
    if dry_run:
        _report(name, "Remove service")
        return
    if status != "Stopped":
        _change_service_state(name, starting=False, report=report, stage=stage)
    _sc("delete", name, report=report, stage=stage)


def service_exists(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether the SCM knows ``name``.

    A caller that is about to create or remove a service needs to know which of
    the two it is doing, and ``sc.exe query`` answering is that fact.
    """
    return _service_status(name, report=report, stage=stage) is not None


def _service_status(
    name: str, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> str | None:
    """Return the SCM status of ``name``, or ``None`` when no such service exists.

    WHY a PowerShell child: ``Get-Service`` is the only live read of the service
    control manager, and keeping it behind this one function leaves the
    create-or-update rule testable off Windows.
    """
    completed = _powershell(
        _SERVICE_STATUS_SCRIPT.replace("__NAME__", _quote(name)),
        report=report,
        stage=stage,
    )
    reported = completed.stdout.strip()
    return reported or None


def _change_service_state(
    name: str,
    *,
    starting: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Start or stop the service ``name``, raising when the SCM refuses.

    WHY a PowerShell child: ``Start-Service`` and ``Stop-Service`` exist only
    inside a PowerShell session, which this process does not have.
    """
    script = _START_SCRIPT if starting else _STOP_SCRIPT
    _powershell(script.replace("__NAME__", _quote(name)), report=report, stage=stage)


def _sc(
    *arguments: str, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Run one ``sc.exe`` invocation, streaming both streams live under its label.

    The exit status is never read, so a refusal is left to the ``Get-Service``
    read that follows rather than reported here.
    """
    # WHY one function: ``sc.exe`` is the service control manager's own client,
    # so every service mutation this module performs reaches the host through
    # here and nowhere else.
    stream.run(
        (process.executable("sc"), *arguments),
        display=stream.Display.LIVE,
        label="system-service",
        check=False,
        report=report,
        stage=stage,
    )


def _powershell(
    script: str,
    *,
    label: str = "system-service",
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> process.Completed:
    """Run one PowerShell program under ``label`` and return its captured result."""
    # WHY one function: Get-Service, Start-Service, and Stop-Service exist only
    # inside a PowerShell session, which this process does not have, so the
    # service cmdlets are the Windows-only side effect and this is their one spawn.
    return stream.run(
        (process.executable("powershell"), "-NoProfile", "-Command", script),
        display=stream.Display.LIVE,
        label=label,
        out=sys.stderr,
        err=sys.stderr,
        check=True,
        report=report,
        stage=stage,
    )


def _quote(value: str) -> str:
    """Quote ``value`` for a single-quoted PowerShell string."""
    return "'" + value.replace("'", "''") + "'"


def create_hub(
    user_home: Path,
    *,
    local_app_data: Path | None = None,
    program_data: Path | None = None,
    dry_run: bool = False,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create ``user_home/.nucleus`` with its ``user`` and ``system`` junctions.

    This is the Windows hub mirror of ``nucleus.core.roots.create_hub``: the
    ``user`` entry points at the USER root and the ``system`` entry at the SYSTEM
    root. A junction is used rather than a symbolic link because both targets are
    local, same-volume directories and a junction needs no symlink privilege.

    An entry that already points elsewhere is recreated, and one that points
    where it should is left alone. ``local_app_data`` and ``program_data``
    override the two roots, defaulting to ``%LOCALAPPDATA%`` and
    ``%ProgramData%``. ``dry_run`` reports the whole operation and performs none
    of it, since the hub directory and both entries are the one mutation.
    ``report`` and ``stage`` flow to each junction's PowerShell child.
    """
    hub_dir = user_home / _HUB_NAME
    if dry_run:
        _report(
            hub_dir, "create the .nucleus hub directory and its user/system junctions"
        )
        return
    user_root = _root(local_app_data, "LOCALAPPDATA")
    system_root = _root(program_data, "ProgramData")

    hub_dir.mkdir(parents=True, exist_ok=True)
    for entry, target in zip(_HUB_LINKS, (user_root, system_root), strict=True):
        _link_junction(hub_dir / entry, target, report=report, stage=stage)

    _emit(
        f"created hub at '{hub_dir}' (user -> '{user_root}', "
        f"system -> '{system_root}')",
        None,
        command=_HUB_COMMAND,
    )


def _root(override: Path | None, variable: str) -> Path:
    """Return ``override``, or the root below the directory ``variable`` names.

    ``override`` wins; otherwise the variable's value is read, and an absent or
    blank value raises instead of resolving a relative path below the working
    directory.
    """
    if override is not None:
        return override
    value = os.environ.get(variable, "")
    if not value.strip():
        raise MiscError("Cannot bind argument to parameter 'Path' because it is null.")
    return Path(value) / _ROOT_NAME


def _link_junction(
    link: Path,
    target: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Point ``link`` at the directory ``target`` with a junction, recreating it when it moved.

    WHY one function: a junction is a Windows reparse point, so a host without
    that machinery performs nothing instead of creating a symbolic link, which
    needs a privilege the provisioned account may not hold.

    A missing target and a real directory in the entry's place both raise. An
    existing entry pointing where it should is left alone, and a moved symlink or
    junction is removed before its replacement is created.
    """
    if sys.platform != "win32":
        return
    if not target.is_dir():
        raise MiscError(f"{_HUB_COMMAND}: junction target does not exist: {target}")
    if link.exists() or link.is_symlink() or link.is_junction():
        if link.resolve() == target.resolve():
            return
        if link.is_dir() and not link.is_symlink() and not link.is_junction():
            raise MiscError(f"{_HUB_COMMAND}: refused to replace the directory {link}")
        # WHY rmdir for a junction: Path.unlink documents that a directory path
        # uses rmdir instead, while a symlink uses unlink.
        if link.is_junction():
            link.rmdir()
        else:
            link.unlink()
    _create_junction(link, target, report=report, stage=stage)


def _create_junction(
    link: Path,
    target: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Create ``link`` as a Windows junction to the directory ``target``.

    WHY PowerShell: ``New-Item -ItemType Junction`` creates a reparse point
    without the symbolic-link privilege. The resolved target and the link are
    single-quoted through :func:`_quote`, so an apostrophe in either path stays
    literal instead of ending the PowerShell string.
    """
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        f"New-Item -ItemType Junction -Path {_quote(str(link))} "
        f"-Target {_quote(str(target.resolve()))} -ErrorAction Stop | Out-Null"
    )
    try:
        _powershell(script, label=_HUB_COMMAND, report=report, stage=stage)
    except process.CommandFailed as error:
        raise MiscError(
            f"{_HUB_COMMAND}: failed to create junction '{link}' -> '{target}': {error}"
        ) from error


def litellm_key_specs(catalog_path: Path) -> tuple[KeySpec, ...]:
    """Return the catalog entries whose consumers include litellm, in catalog order.

    The filter has exactly one meaning, which is that the secret is consumed by
    litellm; the POSIX half, ``envLib.mkSecretArgsForConsumer``, applies the same
    predicate to the same data, so both hosts select the identical set. A scalar
    ``consumers`` value counts as a one-member list.

    A missing catalog, one without a ``secrets`` array, and one that does not
    parse are all raised: a silently empty key set is indistinguishable from a
    healthy gateway with no credentials. An entry contributes only its own
    ``name`` and ``envVar``, because resolving the key file is the wrapper's job.
    """
    if not catalog_path.is_file():
        raise MiscError(f"env-secrets catalog not found: {catalog_path}")
    document = _object(jsonio.read(catalog_path))
    secrets = None if document is None else document.get(_SECRETS_KEY)
    if secrets is None:
        raise MiscError(f"env-secrets catalog has no 'secrets' array: {catalog_path}")
    # WHY the wrap: a lone object is read as a one-member list, so one with no
    # consumers selects nothing instead of stopping the apply.
    # WHY the sequence cast: the recursive `JSON` alias loses its type arguments
    # when `isinstance` narrows it to a list.
    entries = (
        cast("Sequence[JSON]", secrets) if isinstance(secrets, list) else (secrets,)
    )
    specs: list[KeySpec] = []
    for raw in entries:
        entry = _object(raw)
        if entry is None:
            continue
        if not _consumed_by_litellm(entry.get(_CONSUMERS_FIELD)):
            continue
        name = entry.get(_NAME_FIELD)
        env_var = entry.get(_ENV_VAR_FIELD)
        specs.append(
            KeySpec(
                name=name if isinstance(name, str) else "",
                env_var=env_var if isinstance(env_var, str) else "",
            )
        )
    return tuple(specs)


def _consumed_by_litellm(consumers: JSON) -> bool:
    """Return whether ``consumers`` names litellm, case-insensitively.

    WHY casefolded here: the catalog's consumer names are lowercase today, so an
    explicit fold keeps a recased entry selected instead of silently dropped.
    """
    if isinstance(consumers, str):
        return consumers.casefold() == _LITELLM
    if not isinstance(consumers, list):
        return False
    return any(
        isinstance(item, str) and item.casefold() == _LITELLM
        for item in cast("Sequence[JSON]", consumers)
    )


def _object(value: JSON) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another JSON shape."""
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def _report(target: Path | str, action: str) -> None:
    """Write the dry-run line for ``action`` on ``target`` and skip the change."""
    print(f'What if: Performing the operation "{action}" on target "{target}".')


def _emit(message: str, level: Level | None, *, command: str) -> None:
    """Write one console line for ``command``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

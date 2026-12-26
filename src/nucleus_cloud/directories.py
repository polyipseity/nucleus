"""The mount and replica directories the cloud-mount step converges first.

The cloud-mount step runs between the write boundary and the launch-agent
refresh: it creates each enabled mount's directory, refuses anything already
occupying one, links the macOS iCloud replica to Apple's own CloudDocs area, and
reports a mount whose last attempt was blocked with the remedy that attempt
recorded.

WHY a real directory on macOS too: rclone stats the mount point before mounting,
so the mount never creates one for us; the point lives in the user's home
directory on every host.

WHY a symlink at a mount point is refused rather than followed or deleted: it is
either the leftover of the retired ``/Volumes`` layout, whose mount point never
existed so the link dangles, or a user-placed link. Only the operator knows
which, so the line names the target and a paste-ready remedy.

WHY the blocked-mount line is a warning: failing the apply there would block
convergence of everything else for a state this step cannot fix.

The drive list is not declared here. ``src/nucleus_cloud/cloud-drives.nix`` builds the
two documents from the user registry and passes them in, and
:mod:`nucleus_windows.cloud_drive_catalog` reads the same registry for Windows,
so each host keeps exactly one owner of the list.
"""

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn, cast

from nucleus.core import fs, jsonio, output, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_cloud import console

"""The label every cloud probe line carries."""
_LABEL = "cloud"

"""Public API of this module."""
__all__ = ("parse", "provision")

"""The command every reported line carries."""
_LABEL = "cloud-drives"

"""The directory every mount point and replica lives below."""
_CLOUDS = "clouds"

"""Apple's native CloudDocs area, the one iCloud replica that must stay a link."""
_ICLOUD_NATIVE = Path("Library", "Mobile Documents")


def provision(
    home: Path,
    mounts: Sequence[JSON],
    replicas: Sequence[JSON],
    svc_command: Sequence[str],
) -> None:
    """Create each mount and replica directory, and report each blocked mount.

    ``mounts`` carries ``{localPath, serviceLabel}`` rows and ``replicas``
    carries ``{localPath, name, isSpecialICloud}`` rows, both built by the Nix
    module. ``svc_command`` is the ``nucleus svc`` argv the caller owns.

    WHY ``svc_command`` arrives as an argument rather than a bare name on PATH:
    repository code must reach a nucleus command by the path its owner supplies,
    never by a name a stale profile could answer.

    Raises:
        console.CloudError: When a declared path is occupied by something this
            step never made, or the document is malformed. Both are already
            reported, so the caller only returns the code.
    """
    if not svc_command:
        console.error("missing the nucleus svc command", show_usage=True)
    fs.ensure_dir(home / _CLOUDS)
    for row in mounts:
        entry = _entry(row, "mount")
        local = _text(entry, "localPath", "mount")
        label = _optional_text(entry, "serviceLabel")
        _ensure_directory(home / local, local, label)
        if label:
            _report_blocked(svc_command, label, local)
    for row in replicas:
        entry = _entry(row, "replica")
        local = _text(entry, "localPath", "replica")
        name = _text(entry, "name", "replica")
        if entry.get("isSpecialICloud") is True:
            _link_icloud(home / local, home / _ICLOUD_NATIVE, name)
        else:
            _ensure_directory(home / local, name, "")


def _ensure_directory(path: Path, display: str, service_label: str) -> None:
    """Create ``path`` as a real directory, refusing a symlink or a file there.

    ``service_label`` names the supervisor unit that would own a mount at this
    path (a macOS LaunchAgent label or a systemd unit base name), so the remedy
    can quote it. It may be empty.
    """
    if path.is_symlink():
        _refuse(
            f"{path} is a symlink to {path.readlink()}; "
            f"{_symlink_remedy(path, service_label)}",
            display,
        )
    if path.exists() and not path.is_dir():
        _refuse(
            f"{path} exists and is not a directory; fix manually and re-apply", display
        )
    # WHY not an error: only a provider repair brings the volume back, and the
    # mount records that itself once it attaches. The marker is boot-scoped.
    fs.ensure_dir(path)


def _symlink_remedy(path: Path, service_label: str) -> str:
    """Return the operator remedy for a symlink at ``path``.

    WHY ``$(id -u)`` stays literal: the operator pastes the command, and the
    placeholder is what makes it current for whoever runs it.
    """
    if not service_label:
        return "fix manually and re-apply"
    return (
        "if a cloud drive mount is still attached there, unload its agent with "
        f'launchctl bootout "gui/$(id -u)/{service_label}", then remove the '
        f'symlink with rm "{path}" and re-apply'
    )


def _link_icloud(path: Path, native_target: Path, display: str) -> None:
    """Point the iCloud replica at native CloudDocs storage, refusing anything else.

    WHY a link to Apple's own area rather than a managed directory: a second
    managed tree beside the native iCloud integration would sync the same bytes
    twice. ``isSpecialICloud`` is set at Nix eval time, on Darwin only.
    """
    if path.is_symlink():
        # WHY the resolve: Windows reports an absolute target in its
        # extended-length form, so comparing the stored target with the native
        # directory refuses a link that already reaches it.
        if path.resolve() != native_target.resolve():
            _refuse(
                f"{path} must symlink to {native_target}; fix manually and re-apply"
            )
        return
    if path.exists():
        _refuse(
            f"{path} exists and is not the native iCloud symlink; "
            "fix manually and re-apply"
        )
    path.symlink_to(native_target)
    _report(f"linked {path} -> {native_target} (native iCloud replica path).", display)


def _report_blocked(svc_command: Sequence[str], label: str, local: str) -> None:
    """Report a mount whose last attempt this boot was blocked, with its remedy."""
    try:
        blocked = _probe((*svc_command, "health", "is-blocked", label))
        if not blocked:
            return
        blocked_class = _probe((*svc_command, "health", "field", label, "class"))
        remedy = _probe((*svc_command, "health", "field", label, "remedy"))
    except OSError as error:
        # WHY a warning rather than an error: the record is advisory, and failing
        # the whole apply would block convergence this step cannot repair. The
        # line names the command so a broken install is not silent.
        _report(
            f"cannot query the mount health record: {error}",
            local,
            level=Level.WARNING,
        )
        return
    _report(
        f"the last mount attempt was blocked ({blocked_class or 'unknown'}); {remedy}",
        local,
        level=Level.WARNING,
    )


def _probe(argv: Sequence[str]) -> str:
    """Return the command's trimmed stdout, or ``""`` when it failed.

    WHY a failing probe is not an error: the record is advisory, and the mount
    reports its own state again once it attaches. A failed probe therefore
    yields the empty string.
    """
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return ""
    return completed.stdout.strip()


def _entry(value: JSON, kind: str) -> Mapping[str, JSON]:
    """Return ``value`` as one declared row."""
    if not isinstance(value, Mapping):
        _refuse(f"{kind} row is not an object: {value!r}")
    return cast("Mapping[str, JSON]", value)


def _text(entry: Mapping[str, JSON], key: str, kind: str) -> str:
    """Return ``entry[key]`` as a non-empty string, since a row's path has no default."""
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        _refuse(f"{kind} row has no string {key!r}: {jsonio.dumps(entry).strip()}")
    return value


def _optional_text(entry: Mapping[str, JSON], key: str) -> str:
    """Return ``entry[key]`` as a string, or ``""`` for the null the Nix writes."""
    value = entry.get(key)
    return value if isinstance(value, str) else ""


def parse(document: str, name: str) -> tuple[JSON, ...]:
    """Return the JSON array ``document`` holds."""
    try:
        parsed: JSON = jsonio.loads(document, source=name)
    except ValueError as cause:
        _refuse(str(cause))
    if not isinstance(parsed, list):
        _refuse(f"{name} must be a JSON array")
    return tuple(cast("list[JSON]", parsed))


def _report(message: str, display: str, *, level: Level | None = None) -> None:
    """Write one line under this step's label, scoped to ``display``."""
    output.emit(
        f"{_LABEL} ({display})",
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _refuse(message: str, display: str | None = None) -> NoReturn:
    """Write one error line scoped to ``display`` and abandon the run.

    Raises:
        console.CloudError: Always, already reported, so the caller returns the
            code without printing the message twice.
    """
    output.emit(
        _LABEL if display is None else f"{_LABEL} ({display})",
        message,
        level=Level.ERROR,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    raise console.CloudError(message, 1, reported=True)

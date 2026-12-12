"""Where ``nucleus svc`` finds its host, its registry, its roots, and its boot.

The resolvers here cover the host name, the recorded repository root, the log
roots, and the boot identity. The log-root readers duplicate
:mod:`nucleus_logs.context` for the same reason that module duplicates
:mod:`nucleus_gc.context`: hoisting them into :mod:`nucleus.core` is a later
slice.
"""

import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, repo
from nucleus_svc import console

"""Public API of this module."""
__all__ = (
    "ROOT_ENV",
    "boot_id",
    "elevated",
    "host_name",
    "log_dir",
    "real_uid",
    "repository_root",
    "services_document",
    "services_json",
    "state_dir",
    "system_log_dir",
    "uid",
    "user_root",
)

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that overrides the USER root."""
ROOT_ENV = "NUCLEUS_USER_ROOT"

"""The environment variable that overrides the USER log root."""
_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The sentinel for a boot time the OS could not report."""
_BOOT_UNKNOWN = "unknown"

"""The host keys the service registry carries for the hosts this command serves."""
_HOST_KEYS: Mapping[str, str] = {
    "darwin": "MacBook",
    "linux": "NixOS",
    "win32": "Windows",
}


def host_name() -> str:
    """Return ``NUCLEUS_HOST`` when set, else this platform's registry host key."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    return _HOST_KEYS.get(sys.platform, "Unknown")


def repository_root() -> Path:
    """Return the live checkout the registry is read from."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.SvcError(str(error)) from error


def services_json() -> Path:
    """Return the canonical service registry path."""
    return repository_root() / "src" / "modules" / "services.json"


def services_document() -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry."""
    try:
        document = jsonio.read(services_json())
    except (OSError, ValueError) as error:
        raise console.SvcError(str(error)) from error
    object_document = object_of(document)
    if object_document is None:
        raise console.SvcError(f"{services_json()}: not a JSON object")
    return object_document


def real_uid() -> int:
    """Return the invoking user's uid even when the command runs under sudo."""
    if elevated():
        sudo_uid = os.environ.get("SUDO_UID", "")
        if sudo_uid.isdigit():
            return int(sudo_uid)
    return uid()


def elevated() -> bool:
    """Return whether the process runs as root, on a platform that carries a uid."""
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and geteuid() == 0


def uid() -> int:
    """Return the process uid, or 0 where the platform has none."""
    getuid = getattr(os, "getuid", None)
    return getuid() if getuid is not None else 0


def user_root() -> Path:
    """Return the USER native root, honouring ``NUCLEUS_USER_ROOT``."""
    override = os.environ.get(ROOT_ENV)
    if override:
        return Path(override)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "nucleus"
    return home / ".local" / "share" / "nucleus"


def state_dir() -> Path:
    """Return the per-instance service health directory under the USER root."""
    return user_root() / "state" / "service-stats"


def log_dir() -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``."""
    return _log_root("logDir", _LOG_ENV)


def system_log_dir() -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``."""
    return _log_root("systemLogDir", _SYSTEM_LOG_ENV)


def boot_id() -> str:
    """Return the value constant within one boot, or the not-evidence sentinel.

    The sources are ``/proc/stat`` btime, ``uptime -s`` where ``/proc`` is
    unavailable, ``sysctl kern.boottime``, and ``who -b``, the only one that works
    where sysctl is denied. A boot the
    OS cannot report keeps a block standing rather than re-admitting a storm.
    """
    for source in (
        _proc_boot_time,
        _uptime_boot_time,
        _sysctl_boot_time,
        _who_boot_time,
    ):
        value = source()
        if value:
            return value
    return _BOOT_UNKNOWN


def object_of(value: jsonio.JSON | None) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _log_root(field: str, environment: str) -> Path:
    """Return one managed log root from its override or the registry's ``$logging``."""
    override = os.environ.get(environment)
    if override:
        return Path(override)
    document = services_document()
    logging = object_of(document.get("$logging"))
    if logging is None:
        raise console.SvcError(f"{services_json()}: no $logging")
    host = object_of(logging.get(host_name()))
    if host is None:
        raise console.SvcError(f"no $logging entry for host '{host_name()}'")
    template = host.get(field)
    if not isinstance(template, str) or not template:
        raise console.SvcError(
            f"$logging entry for host '{host_name()}' has no {field}"
        )
    return _expand_template(template)


def _expand_template(template: str) -> Path:
    """Return ``template`` with its ``~`` and ``%NAME%`` forms expanded.

    WHY every field expands: the Windows templates carry ``%LOCALAPPDATA%`` and
    ``%ProgramData%``, and no POSIX shell resolves that form, so the Windows log
    roots reached this command as literal directory names. The expansion mirrors
    :mod:`nucleus_logs.context`, which reads the same registry block.
    """
    return Path(_expand_percent(_expand_home(template)))


def _expand_percent(template: str) -> str:
    """Return ``template`` with each set ``%NAME%`` replaced by its value.

    An unset name stays literal, as ``[Environment]::ExpandEnvironmentVariables``
    leaves it.
    """

    def _replace(match: re.Match[str]) -> str:
        """Return the variable's value, or the whole match when it is unset."""
        return os.environ.get(match.group(1), match.group(0))

    return re.sub(r"%([^%]+)%", _replace, template)


def _expand_home(template: str) -> str:
    """Return ``template`` with a leading ``~/`` replaced by this home directory."""
    if template == "~":
        return str(Path.home())
    if template.startswith("~/"):
        return str(Path.home() / template.removeprefix("~/"))
    return template


def _proc_boot_time() -> str:
    """Return ``btime`` from ``/proc/stat``, or the empty string when absent."""
    path = Path("/proc/stat")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        if line.startswith("btime "):
            value = line.removeprefix("btime ").strip()
            if value.isdigit():
                return value
    return ""


def _uptime_boot_time() -> str:
    """Return ``uptime -s``, which macOS does not carry."""
    completed = process.run(("uptime", "-s"), check=False)
    return completed.stdout.strip() if completed.ok else ""


def _sysctl_boot_time() -> str:
    """Return the ``sec = <n>`` field of ``sysctl kern.boottime``."""
    completed = process.run(("sysctl", "-n", "kern.boottime"), check=False)
    if not completed.ok:
        return ""
    for part in completed.stdout.replace(",", " ").split():
        if part.isdigit():
            return part
    return ""


def _who_boot_time() -> str:
    """Return the boot stamp ``who -b`` prints, which carries no year."""
    completed = process.run(("who", "-b"), check=False)
    if not completed.ok:
        return ""
    # WHY rpartition: `who -b` spells the stamp after the last `boot`, exactly
    # as `sed 's/.*boot *//'` reads it.
    _before, _marker, stamp = completed.stdout.rpartition("boot")
    return " ".join(stamp.split())

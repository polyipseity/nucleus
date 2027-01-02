"""Where ``nucleus svc`` finds its host, its registry, its roots, and its boot.

The resolvers here cover the host name, the recorded repository root, the USER
and SYSTEM roots from :mod:`nucleus.core.roots`, the log roots from
:mod:`nucleus.core.services`, and the boot identity. ``user_root`` honours
``NUCLEUS_USER_ROOT``, which the Windows SYSTEM watchdog uses for the primary
user's USER store; ``system_root`` has no override.
"""

import getpass
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, platform_, process, repo, roots, services, stream
from nucleus.core.identity import SVC
from nucleus_svc import console

if sys.platform != "win32":
    import pwd

"""Public API of this module."""
__all__ = (
    "InvokingUser",
    "boot_id",
    "elevated",
    "host_name",
    "invoking_user",
    "log_dir",
    "real_uid",
    "repository_root",
    "services_document",
    "services_json",
    "system_log_dir",
    "system_root",
    "uid",
    "user_root",
)

"""The environment variable that overrides the services registry path."""
_SERVICES_JSON_ENV = "NUCLEUS_SERVICES_JSON"

"""The environment variable that overrides the USER log root."""
_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The environment variable that names the activation target user."""
_USERNAME_ENV = "NUCLEUS_USERNAME"

"""The sentinel for a boot time the OS could not report."""
_BOOT_UNKNOWN = "unknown"


def host_name() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def repository_root() -> Path:
    """Return the live checkout the registry is read from."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.SvcError(str(error)) from error


def services_json() -> Path:
    """Return the services registry path, preferring ``NUCLEUS_SERVICES_JSON``."""
    override = os.environ.get(_SERVICES_JSON_ENV)
    if bool(override):
        return Path(override)
    return services.registry_path(repository_root())


def services_document() -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry."""
    try:
        return services.read_registry(services_json())
    except services.ServicesError as error:
        raise console.SvcError(str(error)) from error


def real_uid() -> int:
    """Return the invoking user's uid even when the command runs under sudo."""
    if elevated():
        sudo_uid = os.environ.get("SUDO_UID", "")
        if sudo_uid.isdigit():
            return int(sudo_uid)
    return uid()


@dataclass(frozen=True, slots=True)
class InvokingUser:
    """The user a command acts for, by login name and numeric uid."""

    name: str
    uid: int


def invoking_user() -> InvokingUser | None:
    """Return the invoking user, or ``None`` when an elevated run cannot name it.

    WHY one resolver: the user registry lookup reads the login name while the
    launchd user domain needs the uid, and two independent guesses would
    disagree about which user a prefix expansion stands for. An elevated run
    prefers the activation target named by ``NUCLEUS_USERNAME``, then the
    ``SUDO_USER`` and ``SUDO_UID`` pair; the current uid answers otherwise. An
    elevated run that carries no resolvable target is unresolved rather than
    guessed at as root or as nobody.
    """
    sudo_name = os.environ.get("SUDO_USER", "")
    sudo_uid = os.environ.get("SUDO_UID", "")
    if elevated():
        explicit = os.environ.get(_USERNAME_ENV)
        if explicit is not None:
            target_uid = _named_uid(explicit)
            if target_uid is None:
                return None
            return InvokingUser(name=explicit, uid=target_uid)
        if sudo_uid.isdigit():
            return InvokingUser(name=sudo_name or _login_name(), uid=int(sudo_uid))
        return None
    if sudo_uid.isdigit():
        return InvokingUser(name=sudo_name or _login_name(), uid=int(sudo_uid))
    name = sudo_name or _login_name()
    return InvokingUser(name=name, uid=uid()) if name else None


def _named_uid(name: str) -> int | None:
    """Return the account uid for ``name``, or ``None`` when it cannot resolve."""
    if not name or sys.platform == "win32" or not hasattr(pwd, "getpwnam"):
        return None
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        return None


def _login_name() -> str:
    """Return the login name of the current process, empty when none is known."""
    try:
        return getpass.getuser()
    except OSError:
        return ""


def elevated() -> bool:
    """Return whether the process runs as root, on a platform that carries a uid."""
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and cast("Callable[[], int]", geteuid)() == 0


def uid() -> int:
    """Return the process uid, or 0 where the platform has none."""
    getuid = getattr(os, "getuid", None)
    return cast("Callable[[], int]", getuid)() if getuid is not None else 0


def user_root() -> Path:
    """Return the USER native root, honouring ``NUCLEUS_USER_ROOT``.

    The USER store of scope-owned service state lives below this root.
    """
    return roots.user_root(platform_.current_host())


def system_root() -> Path:
    """Return the SYSTEM native root of the current host.

    The SYSTEM store of scope-owned service state lives below this root, which
    has no per-process override.
    """
    return roots.system_root(platform_.current_host())


def log_dir() -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``.

    User-scope service capture writes below this root.
    """
    return _managed_log_root("logDir", _LOG_ENV)


def system_log_dir() -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``.

    System-scope service capture writes below this root.
    """
    return _managed_log_root("systemLogDir", _SYSTEM_LOG_ENV)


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


def _managed_log_root(field: str, environment: str) -> Path:
    """Return one managed log root from its override or the registry's ``$logging``."""
    override = os.environ.get(environment)
    if bool(override):
        return Path(override)
    document = services_document()
    path = services_json()
    try:
        template = services.log_template(document, path, host_name(), field)
    except services.ServicesError as error:
        raise console.SvcError(str(error)) from error
    return services.expand_template(template)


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


def _boot_probe(argv: Sequence[str]) -> process.Completed:
    """Run one read-only boot-identity probe without repeating its output."""
    return stream.run(
        argv,
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.BACKGROUND,
        label=SVC.name,
        check=False,
    )


def _uptime_boot_time() -> str:
    """Return ``uptime -s``, which macOS does not carry."""
    completed = _boot_probe(("uptime", "-s"))
    return completed.stdout.strip() if completed.ok else ""


def _sysctl_boot_time() -> str:
    """Return the ``sec = <n>`` field of ``sysctl kern.boottime``."""
    completed = _boot_probe(("sysctl", "-n", "kern.boottime"))
    if not completed.ok:
        return ""
    for part in completed.stdout.replace(",", " ").split():
        if part.isdigit():
            return part
    return ""


def _who_boot_time() -> str:
    """Return the boot stamp ``who -b`` prints, which carries no year."""
    completed = _boot_probe(("who", "-b"))
    if not completed.ok:
        return ""
    # WHY rpartition: `who -b` spells the stamp after the last `boot`, exactly
    # as `sed 's/.*boot *//'` reads it.
    _before, _marker, stamp = completed.stdout.rpartition("boot")
    return " ".join(stamp.split())

"""Where ``nucleus gc`` reads its host, roots, and the checkout it operates on.

The log-root templates and registry errors come from
:mod:`nucleus.core.services`.
"""

import os
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, nixconf, platform_, repo, roots, services, stream
from nucleus.core.platform_ import Host, current_host
from nucleus_gc import console

"""Public API of this module."""
__all__ = (
    "DEFAULT_PRIVILEGE",
    "SUDO_PREFIX",
    "Privilege",
    "export_environment",
    "host_name",
    "is_darwin",
    "is_root",
    "log_dir",
    "login_name",
    "merge_nix_config",
    "repository_root",
    "require_command",
    "services_document",
    "system_log_dir",
    "target_home",
    "user_root",
)

"""The environment variables that override the log roots."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The immutable noninteractive sudo prefix every GC escalation carries."""
SUDO_PREFIX: tuple[str, ...] = ("sudo", "-n")


@dataclass(frozen=True, slots=True)
class Privilege:
    """The immutable sudo prefix an invocation uses for every privileged call."""

    sudo_prefix: tuple[str, ...]


"""The default privilege for noninteractive and scheduled-root invocations."""
DEFAULT_PRIVILEGE = Privilege(sudo_prefix=SUDO_PREFIX)


def host_name() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def is_darwin() -> bool:
    """Return whether this host is macOS, as ``uname -s`` reports it."""
    return current_host() == Host.MACOS


def is_windows() -> bool:
    """Return whether this host is Windows."""
    return current_host() == Host.WINDOWS


def is_root() -> bool:
    """Return whether the effective uid is 0, as ``id -u`` reports it."""
    # WHY getattr: `geteuid` is POSIX-only, and this module must still import on
    # Windows so the dispatcher can refuse the command there.
    geteuid = getattr(os, "geteuid", None)
    return geteuid is not None and cast("Callable[[], int]", geteuid)() == 0


def login_name() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return os.environ.get("USER") or _login_from_child()


def _login_from_child() -> str:
    """Return the login name from ``id -un`` when ``USER`` is unset."""
    return stream.run(
        ("id", "-un"),
        display=stream.Display.LIVE,
        label="gc",
        out=sys.stderr,
        err=sys.stderr,
        check=True,
    ).stdout.strip()


def user_root() -> Path:
    """Return the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    return roots.user_root(current_host())


def repository_root() -> Path:
    """Return the live checkout the store and artifact steps operate on."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.GcError(str(error)) from error


def target_home(username: str) -> Path:
    """Return ``username``'s home directory, refusing an unresolvable name.

    WHY ``expanduser``: it is the standard resolver for a named home directory on
    POSIX, and ``pwd`` is unavailable on Windows, where this command refuses to
    run before reaching any scheduler step. An unexpanded result is refused
    instead of standing in for a home directory nobody resolved.
    """
    home = Path(os.path.expanduser(f"~{username}"))
    if str(home) == f"~{username}":
        raise console.GcError(f"cannot resolve the home directory of '{username}'")
    return home


def merge_nix_config() -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled."""
    return nixconf.nix_config(os.environ.get("NIX_CONFIG"))


def export_environment() -> None:
    """Export ``NIX_CONFIG`` before any child runs."""
    os.environ["NIX_CONFIG"] = merge_nix_config()


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        console.die(f"{name} is required but was not found in PATH")


def services_document(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry that carries the logging roots."""
    try:
        return services.read_registry(services.registry_path(root))
    except services.ServicesError as error:
        raise console.GcError(str(error)) from error


def log_dir(root: Path) -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``."""
    override = os.environ.get(_LOG_DIR_ENV)
    if bool(override):
        return Path(override)
    return _host_log_root(root, "logDir")


def system_log_dir(root: Path) -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``."""
    override = os.environ.get(_SYSTEM_LOG_DIR_ENV)
    if bool(override):
        return Path(override)
    return _host_log_root(root, "systemLogDir")


def _host_log_root(root: Path, field: str) -> Path:
    """Return this host's ``field`` log root from ``root`` with its forms expanded."""
    document = services_document(root)
    path = services.registry_path(root)
    try:
        template = services.log_template(document, path, host_name(), field)
    except services.ServicesError as error:
        raise console.GcError(str(error)) from error
    return services.expand_template(template)


def run_as_user(
    username: str,
    argv: Sequence[str],
    *,
    sudo_prefix: Sequence[str] = SUDO_PREFIX,
) -> list[str]:
    """Return ``argv`` prefixed with the escalation that runs it as ``username``."""
    return [
        *sudo_prefix,
        "-u",
        username,
        "-H",
        "env",
        f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
        *argv,
    ]

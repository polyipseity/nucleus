"""Where ``nucleus cloud`` finds its host, its checkout, its roots, and its user.

The resolvers here cover the host name, the checkout from ``derive_repo_root``,
the login name, the USER root from :mod:`nucleus.core.roots`, and the log root.
The log-root reader duplicates :mod:`nucleus_svc.context` and
:mod:`nucleus_logs.context` for the same reason those duplicate each other:
hoisting one into :mod:`nucleus.core` is a later slice.
"""

import getpass
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, platform_, repo, roots
from nucleus_cloud import console

"""Public API of this module."""
__all__ = (
    "home",
    "host_name",
    "log_dir",
    "object_of",
    "rclone_environment",
    "repository_root",
    "services_document",
    "services_json",
    "uid",
    "user_root",
    "username",
)

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that overrides the USER log root."""
_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The host keys the cloud-drive registry carries for the hosts this command serves."""
_HOST_KEYS: Mapping[str, str] = {
    "darwin": "MacBook",
    "linux": "NixOS",
    "win32": "Windows",
}


def host_name() -> str:
    """Return ``NUCLEUS_HOST`` when set, else this platform's registry host key."""
    override = os.environ.get(_HOST_ENV)
    if bool(override):
        return override
    return _HOST_KEYS.get(sys.platform, "Unknown")


def home() -> Path:
    """Return the invoking user's home directory."""
    return Path.home()


def repository_root() -> Path:
    """Return the live checkout the user registry is read from."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.CloudError(str(error)) from error


def services_json() -> Path:
    """Return the canonical service registry path of the live checkout."""
    return repository_root() / "src" / "modules" / "services.json"


def services_document() -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry."""
    path = services_json()
    if not path.is_file():
        raise console.CloudError(f"services registry not found at {path}")
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        raise console.CloudError(str(error)) from error
    object_document = object_of(document)
    if object_document is None:
        raise console.CloudError(f"{path}: not a JSON object")
    return object_document


def user_root() -> Path:
    """Return the USER native root, honouring ``NUCLEUS_USER_ROOT``.

    WHY the shared resolver: every host's native root is already declared once
    in :mod:`nucleus.core.roots`, and a second copy here read the NixOS path on
    Windows, where the managed rclone passphrase lives under ``%LOCALAPPDATA%``.
    """
    return roots.user_root(platform_.current_host())


def log_dir() -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``."""
    override = os.environ.get(_LOG_ENV)
    if bool(override):
        return Path(override)
    document = services_document()
    logging = object_of(document.get("$logging"))
    if logging is None:
        raise console.CloudError(f"{services_json()}: no $logging")
    host = object_of(logging.get(host_name()))
    if host is None:
        raise console.CloudError(f"no $logging entry for host '{host_name()}'")
    template = host.get("logDir")
    if not isinstance(template, str) or not template:
        raise console.CloudError(
            f"$logging entry for host '{host_name()}' has no logDir"
        )
    return _expand_home(template)


def uid() -> int:
    """Return the process uid, or 0 where the platform has none."""
    getuid = getattr(os, "getuid", None)
    return cast("Callable[[], int]", getuid)() if getuid is not None else 0


def username() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it.

    WHY not ``id -un``: Windows carries no ``id``, and every subcommand resolves
    the registry user, so the child failed there before any replica was read.
    """
    return getpass.getuser()


def rclone_environment() -> Mapping[str, str] | None:
    """Return the child environment carrying the managed rclone passphrase.

    rclone configs may be pass-encrypted, and the shell read the pass file with
    ``$(cat ...)``, which drops the trailing newline. A missing or empty file
    leaves the environment untouched, so children inherit it unchanged.
    """
    path = user_root() / "secrets" / "rclone-config-pass"
    try:
        value = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if not value:
        return None
    environment = dict(os.environ)
    environment["RCLONE_CONFIG_PASS"] = value.rstrip("\n")
    return environment


def object_of(value: jsonio.JSON | None) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _expand_home(template: str) -> Path:
    """Return ``template`` with a leading ``~/`` expanded."""
    if template == "~":
        return home()
    if template.startswith("~/"):
        return home() / template.removeprefix("~/")
    return Path(template)

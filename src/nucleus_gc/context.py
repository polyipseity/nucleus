"""Where ``nucleus gc`` reads its host, roots, and the checkout it operates on.

Every resolver here mirrors a helper ``src/scripts/lib/lib.sh`` exports to the
shell entry points. ``nucleus_apply.env`` holds the same registry resolvers for
the apply flow; hoisting them into :mod:`nucleus.core` is a later slice, so this
module reads ``src/modules/services.json`` directly rather than depending on
another command package.
"""

import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, repo, roots
from nucleus.core.platform_ import Host, current_host
from nucleus_gc import console

"""Public API of this module."""
__all__ = (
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

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that relocates the USER root."""
_USER_ROOT_ENV = "NUCLEUS_USER_ROOT"

"""The environment variables that override the log roots."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The base Nix configuration ``merge_nix_config`` appends ``min-free = 0`` to."""
_NIX_CONFIG_BASE = "experimental-features = nix-command flakes"

"""The line that disables Nix automatic GC."""
_NIX_CONFIG_MIN_FREE = "min-free = 0"

"""The host keys the service registry's ``$logging`` block carries."""
_HOST_KEYS: Mapping[Host, str] = {
    Host.MACOS: "MacBook",
    Host.LINUX: "NixOS",
    Host.WINDOWS: "Windows",
}


def host_name() -> str:
    """Return ``NUCLEUS_HOST`` when set, else this platform's registry host key."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    return _HOST_KEYS[current_host()]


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
    return geteuid is not None and geteuid() == 0


def login_name() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return os.environ.get("USER") or _login_from_child()


def _login_from_child() -> str:
    """Return the login name from ``id -un`` when ``USER`` is unset."""
    return process.run(("id", "-un"), check=True).stdout.strip()


def user_root() -> Path:
    """Return the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    override = os.environ.get(_USER_ROOT_ENV)
    if override:
        return Path(override)
    return roots.defaults(current_host()).user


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


def merge_nix_config(base: str = _NIX_CONFIG_BASE) -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled, as ``merge_nix_config`` does."""
    current = os.environ.get("NIX_CONFIG")
    if current:
        return f"{current}\n{base}\n{_NIX_CONFIG_MIN_FREE}"
    return f"{base}\n{_NIX_CONFIG_MIN_FREE}"


def export_environment() -> None:
    """Export ``NIX_CONFIG`` before any child runs, as the shell entry point did."""
    os.environ["NIX_CONFIG"] = merge_nix_config()


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        console.die(f"{name} is required but was not found in PATH")


def services_document(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the parsed service registry that carries the logging roots."""
    path = root / "src" / "modules" / "services.json"
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise console.GcError(f"{path}: the service registry is not a JSON object")
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", document)


def log_dir(root: Path) -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``."""
    override = os.environ.get(_LOG_DIR_ENV)
    if override:
        return Path(override)
    return _registry_log_root(root, "logDir")


def system_log_dir(root: Path) -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``."""
    override = os.environ.get(_SYSTEM_LOG_DIR_ENV)
    if override:
        return Path(override)
    return _registry_log_root(root, "systemLogDir")


def _registry_log_root(root: Path, field: str) -> Path:
    """Return the registry's ``field`` for this host.

    WHY only ``logDir`` expands ``~``: the shell reader this replaced expanded
    only the USER template and printed the SYSTEM template verbatim, because
    every SYSTEM template is already absolute.
    """
    entry = _object(services_document(root).get("$logging"))
    if entry is None:
        raise console.GcError(
            f"{root / 'src' / 'modules' / 'services.json'}: no $logging"
        )
    host = _object(entry.get(host_name()))
    if host is None:
        raise console.GcError(f"no $logging entry for host '{host_name()}'")
    template = host.get(field)
    if not isinstance(template, str) or not template:
        raise console.GcError(f"$logging entry for host '{host_name()}' has no {field}")
    if field != "logDir":
        return Path(template)
    return _expand_home(template)


def _expand_home(template: str) -> Path:
    """Return ``template`` with a leading ``~/`` replaced by this home directory."""
    if template == "~":
        return Path.home()
    if template.startswith("~/"):
        return Path.home() / template.removeprefix("~/")
    return Path(template)


def run_as_user(username: str, argv: Sequence[str]) -> list[str]:
    """Return ``argv`` prefixed with the escalation that runs it as ``username``."""
    return [
        "sudo",
        "-u",
        username,
        "-H",
        "env",
        f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
        *argv,
    ]


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the same narrowing `services_document` documents.
    return cast("Mapping[str, jsonio.JSON]", value)

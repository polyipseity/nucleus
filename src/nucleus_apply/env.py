"""Where ``nucleus apply`` reads its host, roots, and Nix configuration from.

Every value here mirrors a helper ``src/scripts/lib/lib.sh`` exports to the
shell entry points, so a child started from this command sees the same
environment the shell would have exported.
"""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process, repo
from nucleus.core.platform_ import Host, current_host
from nucleus_apply.console import ApplyError

"""Public API of this module."""
__all__ = (
    "DEFAULT_HEALTH_MIN_FREE_BYTES",
    "PIN_ENV",
    "config_path",
    "ensure_environment",
    "host_name",
    "is_root",
    "log_dir",
    "login_name",
    "machine_age_key_path",
    "merge_nix_config",
    "nix_config",
    "repository_root",
    "require_command",
    "services_document",
    "system_log_dir",
    "user_root",
)

"""The pre-flight free-space floor, matching ``nix.custom.conf``'s ``min-free``."""
DEFAULT_HEALTH_MIN_FREE_BYTES = 16000000000

"""The environment variable that carries the pinned nixpkgs profile to Nix children."""
PIN_ENV = "NUCLEUS_FLAKE_INPUTS_NIXPKGS"

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that relocates the USER root."""
_USER_ROOT_ENV = "NUCLEUS_USER_ROOT"

"""The environment variables that override the log roots."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The environment variable that overrides the derived machine age key path."""
_MACHINE_KEY_ENV = "NUCLEUS_MACHINE_AGE_KEY_FILE"

"""The base Nix configuration ``merge_nix_config`` appends ``min-free = 0`` to."""
_NIX_CONFIG_BASE = "experimental-features = nix-command flakes"

"""The line that disables Nix automatic GC; see ``merge_nix_config`` in ``lib.sh``."""
_NIX_CONFIG_MIN_FREE = "min-free = 0"

"""The runtime config file, from ``$HOME`` to ``nucleus-config``'s location."""
_CONFIG_RELATIVE = Path(".local") / "state" / "nucleus" / "config.json"


def host_name() -> str:
    """Return the host name the shell's ``resolve_nucleus_host`` reports."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    match current_host():
        case Host.MACOS:
            return "MacBook"
        case Host.LINUX:
            return "NixOS"
        case Host.WINDOWS:
            return "Unknown"


def user_root() -> Path:
    """Return the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    override = os.environ.get(_USER_ROOT_ENV)
    if override:
        return Path(override)
    if current_host() == Host.MACOS:
        return Path.home() / "Library" / "Application Support" / "nucleus"
    return Path.home() / ".local" / "share" / "nucleus"


def repository_root() -> Path:
    """Return the live checkout every phase operates on."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise ApplyError(str(error)) from error


def services_document(root: Path) -> dict[str, jsonio.JSON]:
    """Return the parsed service registry that carries the logging roots."""
    path = root / "src" / "modules" / "services.json"
    document = _object(jsonio.read(path))
    if document is None:
        raise ApplyError(f"{path}: the service registry is not a JSON object")
    return dict(document)


def log_dir(root: Path) -> Path:
    """Return the USER log root from the registry, expanded as ``lib.sh`` expands it."""
    override = os.environ.get(_LOG_DIR_ENV)
    if override:
        return Path(override)
    return _expanded_log_root(root, "logDir")


def system_log_dir(root: Path) -> Path:
    """Return the SYSTEM log root from the registry."""
    override = os.environ.get(_SYSTEM_LOG_DIR_ENV)
    if override:
        return Path(override)
    return _expanded_log_root(root, "systemLogDir")


def machine_age_key_path(root: Path) -> Path:
    """Return the derived machine age key beside the SYSTEM log root."""
    override = os.environ.get(_MACHINE_KEY_ENV)
    if override:
        return Path(override)
    return system_log_dir(root).parent / "sops" / "age" / "machine.txt"


def config_path() -> Path:
    """Return the runtime config file ``nucleus-config`` reads and writes.

    WHY the same relative path on every host: ``nucleus_config.store`` and
    ``scripts/config.ps1`` pin one canonical location so automation that reads
    the documented path finds the file on macOS, NixOS, and Windows alike, and
    ``apply_history_get_limit`` in ``lib/apply-history.sh`` reads the same one.
    """
    return Path.home() / _CONFIG_RELATIVE


def merge_nix_config(base: str = _NIX_CONFIG_BASE) -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled, as ``merge_nix_config`` does."""
    current = os.environ.get("NIX_CONFIG")
    if current:
        return f"{current}\n{base}\n{_NIX_CONFIG_MIN_FREE}"
    return f"{base}\n{_NIX_CONFIG_MIN_FREE}"


def nix_config() -> str:
    """Return the configuration this command exports to every Nix child."""
    return merge_nix_config()


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        raise ApplyError(f"{name} is required but was not found in PATH")


def ensure_environment(root: Path) -> None:
    """Export the values ``lib.sh`` exports, so every child inherits them.

    ``NUCLEUS_USER_ROOT`` and ``NIX_CONFIG`` are read by sibling scripts this
    command runs, and ``NUCLEUS_REPO_ROOT`` is how those scripts find the live
    checkout instead of the store snapshot.
    """
    os.environ[_USER_ROOT_ENV] = str(user_root())
    os.environ["NIX_CONFIG"] = nix_config()
    os.environ["NUCLEUS_REPO_ROOT"] = str(root)
    profile_bin = Path.home() / ".nix-profile" / "bin"
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if profile_bin.is_dir() and str(profile_bin) not in entries:
        os.environ["PATH"] = os.pathsep.join([*entries, str(profile_bin)])


def _expanded_log_root(root: Path, field: str) -> Path:
    """Return the registry's ``field`` for this host, with a leading ``~`` expanded."""
    document = services_document(root)
    logging = _object(document.get("$logging"))
    if logging is None:
        raise ApplyError(f"{root / 'src' / 'modules' / 'services.json'}: no $logging")
    entry = _object(logging.get(host_name()))
    if entry is None:
        raise ApplyError(f"no $logging entry for host '{host_name()}'")
    template = entry.get(field)
    if not isinstance(template, str) or not template:
        raise ApplyError(f"$logging entry for host '{host_name()}' has no {field}")
    return _expand_home(template)


def is_root() -> bool:
    """Return whether the effective uid is 0, as ``id -u`` reports it."""
    return process.run(("id", "-u"), check=False).stdout.strip() == "0"


def login_name() -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return process.run(("id", "-un"), check=True).stdout.strip()


def _expand_home(template: str) -> Path:
    """Return ``template`` with a leading ``~/`` replaced by this home directory."""
    if template == "~":
        return Path.home()
    if template.startswith("~/"):
        return Path.home() / template.removeprefix("~/")
    return Path(template)


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)

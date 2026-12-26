"""Where ``nucleus apply`` reads its host, roots, and Nix configuration from.

Every value here resolves an input the command exports to its children, so a
child started from this command sees the same environment.
"""

import os
import shutil
import sys
from pathlib import Path

from nucleus.core import (
    jsonio,
    nixconf,
    platform_,
    repo,
    roots,
    services,
    space,
    stream,
)
from nucleus.core.platform_ import current_host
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
    "nix_store_path",
    "repository_root",
    "require_command",
    "services_document",
    "system_log_dir",
    "user_root",
)

"""The pre-flight free-space floor, read from the shared space policy."""
DEFAULT_HEALTH_MIN_FREE_BYTES = space.load().min_free_bytes

"""The environment variable that carries the pinned nixpkgs profile to Nix children."""
PIN_ENV = "NUCLEUS_FLAKE_INPUTS_NIXPKGS"

"""The environment variables that override the log roots."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The environment variable that overrides the derived machine age key path."""
_MACHINE_KEY_ENV = "NUCLEUS_MACHINE_AGE_KEY_FILE"

"""The runtime config file, from ``$HOME`` to ``nucleus config``'s location."""
_CONFIG_RELATIVE = Path(".local") / "state" / "nucleus" / "config.json"

"""The label every environment probe child carries."""
_STREAM_LABEL = "env"


def host_name() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def user_root() -> Path:
    """Return the USER data root, honouring ``NUCLEUS_USER_ROOT``."""
    return roots.user_root(current_host())


def repository_root() -> Path:
    """Return the live checkout every phase operates on."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise ApplyError(str(error)) from error


def services_document(root: Path) -> dict[str, jsonio.JSON]:
    """Return the parsed service registry that carries the logging roots."""
    try:
        return dict(services.read_registry(services.registry_path(root)))
    except services.ServicesError as error:
        raise ApplyError(str(error)) from error


def log_dir(root: Path) -> Path:
    """Return the USER log root, with its ``~`` and ``%NAME%`` forms expanded."""
    override = os.environ.get(_LOG_DIR_ENV)
    if bool(override):
        return Path(override)
    return _host_log_root(root, "logDir")


def system_log_dir(root: Path) -> Path:
    """Return the SYSTEM log root, with its ``~`` and ``%NAME%`` forms expanded."""
    override = os.environ.get(_SYSTEM_LOG_DIR_ENV)
    if bool(override):
        return Path(override)
    return _host_log_root(root, "systemLogDir")


def machine_age_key_path(root: Path) -> Path:
    """Return the derived machine age key beside the SYSTEM log root."""
    override = os.environ.get(_MACHINE_KEY_ENV)
    if bool(override):
        return Path(override)
    return system_log_dir(root).parent / "sops" / "age" / "machine.txt"


def nix_store_path() -> Path:
    """Return the Nix store path from ``NIX_STORE_DIR``, else ``/nix/store``."""
    override = os.environ.get("NIX_STORE_DIR")
    if bool(override):
        return Path(override)
    return Path("/nix/store")


def config_path() -> Path:
    """Return the runtime config file ``nucleus config`` reads and writes.

    WHY the same relative path on every host: ``nucleus_config.store`` pins one
    canonical location with ``CONFIG_RELATIVE``, so automation that reads the
    documented path finds the file on macOS, NixOS, and Windows alike, and
    ``nucleus_apply.history.limit`` reads the same one.
    """
    return Path.home() / _CONFIG_RELATIVE


def merge_nix_config() -> str:
    """Return ``NIX_CONFIG`` with automatic GC disabled."""
    return nixconf.nix_config(os.environ.get("NIX_CONFIG"))


def nix_config() -> str:
    """Return the configuration this command exports to every Nix child."""
    return merge_nix_config()


def require_command(name: str) -> None:
    """Abandon the run when ``name`` resolves from no directory on ``PATH``."""
    if shutil.which(name) is None:
        raise ApplyError(f"{name} is required but was not found in PATH")


def ensure_environment(root: Path) -> None:
    """Export the environment every child inherits.

    ``NUCLEUS_USER_ROOT`` and ``NIX_CONFIG`` are read by sibling scripts this
    command runs, and ``NUCLEUS_REPO_ROOT`` is how those scripts find the live
    checkout instead of the store snapshot.
    """
    os.environ[roots.USER_ROOT_ENV] = str(user_root())
    os.environ["NIX_CONFIG"] = nix_config()
    os.environ["NUCLEUS_REPO_ROOT"] = str(root)
    profile_bin = Path.home() / ".nix-profile" / "bin"
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if profile_bin.is_dir() and str(profile_bin) not in entries:
        os.environ["PATH"] = os.pathsep.join([*entries, str(profile_bin)])


def _host_log_root(root: Path, field: str) -> Path:
    """Return the registry's ``field`` for this host, with its forms expanded."""
    document = services_document(root)
    path = services.registry_path(root)
    try:
        template = services.log_template(document, path, host_name(), field)
    except services.ServicesError as error:
        raise ApplyError(str(error)) from error
    return services.expand_template(template)


def is_root(*, report: stream.Report | None = None, stage: str = "preflight") -> bool:
    """Return whether the effective uid is 0, as ``id -u`` reports it."""
    return (
        stream.run(
            ("id", "-u"),
            display=stream.Display.LIVE,
            label=_STREAM_LABEL,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
            report=report,
            stage=stage,
        ).stdout.strip()
        == "0"
    )


def login_name(*, report: stream.Report | None = None, stage: str = "preflight") -> str:
    """Return the invoking user's login name, as ``id -un`` reports it."""
    return stream.run(
        ("id", "-un"),
        display=stream.Display.LIVE,
        label=_STREAM_LABEL,
        check=True,
        out=sys.stderr,
        err=sys.stderr,
        report=report,
        stage=stage,
    ).stdout.strip()

"""Where ``nucleus gc`` reads its host, roots, and the checkout it operates on.

The log-root templates and registry errors come from
:mod:`nucleus.core.services`.
"""

import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import (
    jsonio,
    nixconf,
    platform_,
    process,
    repo,
    roots,
    services,
    stream,
    sudo,
)
from nucleus.core.identity import GC
from nucleus.core.platform_ import Host, current_host
from nucleus_gc import console

"""Public API of this module."""
__all__ = (
    "SYSTEM_PROFILES",
    "child",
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
    "system_profile",
    "target_home",
    "user_root",
)

"""The system profile a NixOS host exposes, in checked order."""
SYSTEM_PROFILES = (
    Path("/nix/var/nix/profiles/system"),
    Path("/run/current-system"),
)

"""The environment variables that override the log roots."""
_LOG_DIR_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_DIR_ENV = "NUCLEUS_SYSTEM_LOG_DIR"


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
    """Return the invoking user's login name, preferring ``USER`` then ``USERNAME``."""
    return os.environ.get("USER") or os.environ.get("USERNAME") or _login_from_child()


def _login_from_child() -> str:
    """Return the login name from ``id -un`` when ``USER`` is unset."""
    return child(
        ("id", "-un"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=GC.name,
        check=True,
    ).stdout.strip()


def system_profile() -> Path | None:
    """Return the first existing system profile path, or ``None`` when absent."""
    return next(
        (candidate for candidate in SYSTEM_PROFILES if candidate.exists()), None
    )


def child(
    argv: Sequence[str],
    *,
    display: stream.Display,
    label: str = GC.name,
    reason: stream.HiddenReason | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    watch: stream.LockWatch | None = None,
    merge: bool = False,
    check: bool = False,
) -> process.Completed:
    """Run one gc child under the active step's label, progress, and report.

    An empty ``label`` keeps the child unlabelled for a nested nucleus command
    that prints its own command labels. Outside a step the child keeps ``label``
    and carries no progress or report.
    """
    active = console.state()
    if active is not None and label:
        label = active.label
    if active is None:
        if reason is None and cwd is None and env is None:
            return stream.run(
                argv,
                display=display,
                label=label,
                watch=watch,
                merge=merge,
                check=check,
            )
        return stream.run(
            argv,
            display=display,
            label=label,
            reason=reason,
            cwd=cwd,
            env=env,
            watch=watch,
            merge=merge,
            check=check,
        )
    return stream.run(
        argv,
        display=display,
        label=label,
        reason=reason,
        cwd=cwd,
        env=env,
        watch=watch,
        merge=merge,
        check=check,
        progress=active.progress,
        report=active.report,
        stage=active.stage,
    )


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


def run_as_user(username: str, argv: Sequence[str]) -> list[str]:
    """Return ``argv`` prefixed with the central escalation that runs it as ``username``."""
    return [
        *sudo.SUDO_PREFIX,
        "-u",
        username,
        "-H",
        "env",
        f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
        f"{sudo.NONINTERACTIVE_ENV}=1",
        *argv,
    ]

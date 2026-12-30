"""Where ``nucleus logs`` finds its host, its log roots, and its rotation knobs.

Every resolver here covers the host name, the log roots, and the rotation
defaults the services schema supplies. The log-root templates and their errors
come from :mod:`nucleus.core.services`, and the defaults from
:mod:`nucleus.core.logs_settings`, whose own run-log budget none of them moves.
"""

import os
from pathlib import Path

from nucleus.core import logs_settings, platform_, repo, services
from nucleus_logs import console

"""Public API of this module."""
__all__ = (
    "ROTATION_MAX_SIZE",
    "SCOPES",
    "host_name",
    "repository_root",
    "rotation_default",
    "scope_dir",
    "system_log_dir",
    "user_log_dir",
)

"""The rotation size ``nucleus logs`` and ``nucleus gc`` fall back to with no schema value."""
ROTATION_MAX_SIZE = 10_000_000

"""The scopes ``--scope`` accepts, as the usage line spells them."""
SCOPES = ("user", "system")

"""The environment variable that overrides the USER log root."""
_USER_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_ENV = "NUCLEUS_SYSTEM_LOG_DIR"


def host_name() -> str:
    """Return the canonical host name, preferring ``NUCLEUS_HOST``."""
    return platform_.host_name()


def scope_dir(scope: str) -> Path:
    """Return the managed log root for ``scope``, refusing any other value."""
    match scope:
        case "user":
            return user_log_dir()
        case "system":
            return system_log_dir()
        case _:
            raise console.LogsError(
                f"unknown scope '{scope}' (expected user or system)"
            )


def user_log_dir() -> Path:
    """Return the USER log root, honouring ``NUCLEUS_LOG_DIR``."""
    override = os.environ.get(_USER_LOG_ENV)
    if bool(override):
        return Path(override)
    return _default_log_root("logDir")


def system_log_dir() -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``."""
    override = os.environ.get(_SYSTEM_LOG_ENV)
    if bool(override):
        return Path(override)
    return _default_log_root("systemLogDir")


def repository_root() -> Path:
    """Return the live checkout the rotation defaults are read from."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.LogsError(str(error)) from error


def rotation_default(field: str, fallback: str) -> str:
    """Return the services schema default for ``field``, or ``fallback`` with a warning.

    The core reader owns the schema lookup, its warning, and the fallback; this
    function owns only the failures the command reports as its own F1 errors.

    Raises:
        console.LogsError: When the default ``field`` names is not the shape the
            field needs, so ``nucleus logs`` reports one error line and stops.
    """
    try:
        root = repository_root()
    except console.LogsError:
        return logs_settings.logging_default(None, field, fallback)
    try:
        return logs_settings.logging_default(root, field, fallback)
    except logs_settings.LoggingDefaultError as error:
        raise console.LogsError(str(error)) from error


def _default_log_root(field: str) -> Path:
    """Return this host's ``field`` log root from the registry, its forms expanded."""
    path = services.registry_path(repository_root())
    try:
        document = services.read_registry(path)
        template = services.log_template(document, path, host_name(), field)
    except services.ServicesError as error:
        raise console.LogsError(str(error)) from error
    return services.expand_template(template)

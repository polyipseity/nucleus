"""Where ``nucleus logs`` finds its host, its log roots, and its rotation knobs.

Every resolver here covers the host name, the log roots, and the rotation
defaults the services schema supplies. The log-root templates and their errors
come from :mod:`nucleus.core.services`.
"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, platform_, repo, services
from nucleus_logs import console

"""Public API of this module."""
__all__ = (
    "SCOPES",
    "host_name",
    "repository_root",
    "rotation_default",
    "scope_dir",
    "system_log_dir",
    "user_log_dir",
)

"""The scopes ``--scope`` accepts, as the usage line spells them."""
SCOPES = ("user", "system")

"""The environment variable that overrides the USER log root."""
_USER_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The schema location of the logging defaults."""
_LOGGING_PATH = ("definitions", "loggingEntry", "properties")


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

    A missing, null, or false default is the same case as an absent one.
    """
    try:
        root = repository_root()
    except console.LogsError:
        console.warn(
            f"repo root unresolvable; using the built-in {field} default {fallback}"
        )
        return fallback
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    if not schema.is_file():
        console.warn(
            f"services.schema.json not found; using the built-in {field} default {fallback}"
        )
        return fallback
    value = _schema_value(schema, field)
    if value is None or value is False:
        console.warn(
            f"services.schema.json has no {field} default; using the built-in default {fallback}"
        )
        return fallback
    return _scalar_text(value)


def _schema_value(schema: Path, field: str) -> jsonio.JSON:
    """Return the logging default for ``field``, or ``None`` when the schema has none."""
    node: jsonio.JSON = jsonio.read(schema)
    for key in (*_LOGGING_PATH, field, "default"):
        if not isinstance(node, Mapping):
            return None
        object_node = _object(node)
        if object_node is None or key not in object_node:
            return None
        node = object_node[key]
    return node


def _default_log_root(field: str) -> Path:
    """Return this host's ``field`` log root from the registry, its forms expanded."""
    path = services.registry_path(repository_root())
    try:
        document = services.read_registry(path)
        template = services.log_template(document, path, host_name(), field)
    except services.ServicesError as error:
        raise console.LogsError(str(error)) from error
    return services.expand_template(template)


def _scalar_text(value: jsonio.JSON) -> str:
    """Return ``value`` as scalar text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    raise console.LogsError(
        f"services.schema.json logging default is not a scalar: {value!r}"
    )


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)

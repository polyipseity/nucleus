"""Where ``nucleus logs`` finds its host, its log roots, and its rotation knobs.

Every resolver mirrors a helper ``src/scripts/lib/lib.sh`` exports to the shell
entry point: ``resolve_nucleus_host``, ``nucleus_log_dir``,
``nucleus_system_log_dir``, and the ``logs_schema_default`` reader in
``scripts/logs.sh``. ``nucleus_gc.context`` holds the same registry resolvers
for the GC pipeline; hoisting them into :mod:`nucleus.core` is a later slice, so
this module reads ``src/modules/services.json`` directly.
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, repo
from nucleus.core.platform_ import Host, current_host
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

"""The environment variable that overrides the recorded host name."""
_HOST_ENV = "NUCLEUS_HOST"

"""The environment variable that overrides the USER log root."""
_USER_LOG_ENV = "NUCLEUS_LOG_DIR"

"""The environment variable that overrides the SYSTEM log root."""
_SYSTEM_LOG_ENV = "NUCLEUS_SYSTEM_LOG_DIR"

"""The host keys the service registry's ``$logging`` block carries."""
_HOST_KEYS: Mapping[Host, str] = {
    Host.MACOS: "MacBook",
    Host.LINUX: "NixOS",
    Host.WINDOWS: "Windows",
}

"""The schema location of the logging defaults the shell read with jq."""
_LOGGING_PATH = ("definitions", "loggingEntry", "properties")


def host_name() -> str:
    """Return the host name ``resolve_nucleus_host`` reports."""
    override = os.environ.get(_HOST_ENV)
    if override:
        return override
    return _HOST_KEYS[current_host()]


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
    if override:
        return Path(override)
    return _registry_log_root("logDir")


def system_log_dir() -> Path:
    """Return the SYSTEM log root, honouring ``NUCLEUS_SYSTEM_LOG_DIR``."""
    override = os.environ.get(_SYSTEM_LOG_ENV)
    if override:
        return Path(override)
    return _registry_log_root("systemLogDir")


def repository_root() -> Path:
    """Return the live checkout the rotation defaults are read from."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as error:
        raise console.LogsError(str(error)) from error


def rotation_default(field: str, fallback: str) -> str:
    """Return the services schema default for ``field``, or ``fallback`` with a warning.

    The shell read the value with jq's ``// empty``, so a missing, null, or
    false default is the same case as an absent one.
    """
    try:
        root = repository_root()
    except console.LogsError:
        console.warn(
            f"repo root unresolvable; using the built-in {field} default {fallback}"
        )
        return fallback
    schema = root / "src" / "modules" / "services.schema.json"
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


def _registry_log_root(field: str) -> Path:
    """Return the registry's ``field`` for this host.

    WHY every field expands: ``nucleus_log_path_from_json`` expanded only the
    USER template on POSIX because every POSIX SYSTEM template is already
    absolute. The Windows templates carry ``%ENV%`` in both fields, so both
    expand there (``Expand-NucleusLogPathTemplate`` in
    ``Invoke-LogManagement.ps1`` does the same).
    """
    root = repository_root()
    document = jsonio.read(root / "src" / "modules" / "services.json")
    entry = _object(document)
    logging = _object(entry.get("$logging")) if entry is not None else None
    if logging is None:
        raise console.LogsError(
            f"{root / 'src' / 'modules' / 'services.json'}: no $logging"
        )
    host = _object(logging.get(host_name()))
    if host is None:
        raise console.LogsError(f"no $logging entry for host '{host_name()}'")
    template = host.get(field)
    if not isinstance(template, str) or not template:
        raise console.LogsError(
            f"$logging entry for host '{host_name()}' has no {field}"
        )
    return _expand_template(template)


def _expand_template(template: str) -> Path:
    """Return ``template`` with its ``~`` and ``%NAME%`` forms expanded.

    WHY environment variables expand on every host: the template belongs to the
    registry, not to the running host, and the Windows roots are written with
    ``%LOCALAPPDATA%`` and ``%ProgramData%``. An unset variable stays literal, as
    ``[Environment]::ExpandEnvironmentVariables`` leaves it.
    """
    return Path(_expand_percent(_expand_home(template)))


def _expand_percent(template: str) -> str:
    """Return ``template`` with each set ``%NAME%`` replaced by its value.

    WHY not ``os.path.expandvars``: it reads only the ``$NAME`` form on POSIX,
    so the Windows form needs its own substitution. An unset name stays literal.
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


def _scalar_text(value: jsonio.JSON) -> str:
    """Return ``value`` as ``jq -r`` prints a scalar default."""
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

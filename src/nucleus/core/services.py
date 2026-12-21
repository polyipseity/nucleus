"""The service registry path, its JSON-object read, and its log-template expansion.

``src/nucleus_svc/services.json`` carries one ``$logging`` entry per host, whose
``logDir`` and ``systemLogDir`` templates are the source of every command's log
roots. This module owns the path below a checkout, the object read and its
errors, host-template extraction, and template expansion.
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio

"""Public API of this module."""
__all__ = (
    "ServicesError",
    "expand_template",
    "log_template",
    "read_registry",
    "registry_path",
)

"""The service registry path relative to a checkout root."""
_REGISTRY_RELATIVE = Path("src") / "nucleus_svc" / "services.json"

"""The section of the registry that carries each host's log templates."""
_LOGGING_KEY = "$logging"

"""The Windows form of a template variable, ``%NAME%``."""
_PERCENT = re.compile(r"%([^%]+)%")


class ServicesError(Exception):
    """The service registry is missing, unreadable, or lacks a required entry."""


def registry_path(root: Path) -> Path:
    """Return the service registry path below ``root``."""
    return root / _REGISTRY_RELATIVE


def read_registry(path: Path) -> Mapping[str, jsonio.JSON]:
    """Read the service registry at ``path`` as a JSON object.

    Raises:
        ServicesError: When ``path`` is absent, unreadable, invalid JSON, or not
            a JSON object.
    """
    if not path.is_file():
        raise ServicesError(f"services registry not found at {path}")
    try:
        document = jsonio.read(path)
    except (OSError, ValueError) as error:
        raise ServicesError(str(error)) from error
    object_document = _object_of(document)
    if object_document is None:
        raise ServicesError(f"{path}: not a JSON object")
    return object_document


def log_template(
    document: Mapping[str, jsonio.JSON], path: Path, host: str, field: str
) -> str:
    """Return ``field`` from ``document``'s ``$logging`` entry for ``host``.

    Raises:
        ServicesError: When ``$logging`` is absent, ``host`` has no entry, or the
            field is missing, empty, or not a string.
    """
    logging = _object_of(document.get(_LOGGING_KEY))
    if logging is None:
        raise ServicesError(f"{path}: no {_LOGGING_KEY}")
    entry = _object_of(logging.get(host))
    if entry is None:
        raise ServicesError(f"no {_LOGGING_KEY} entry for host '{host}'")
    template = entry.get(field)
    if not isinstance(template, str) or not template:
        raise ServicesError(f"{_LOGGING_KEY} entry for host '{host}' has no {field}")
    return template


def expand_template(template: str, *, environ: Mapping[str, str] | None = None) -> Path:
    """Return ``template`` as a path with its ``~`` and ``%NAME%`` forms expanded.

    A bare ``~`` or leading ``~/`` resolves against :func:`Path.home`. Each
    ``%NAME%`` resolves from ``environ``, defaulting to ``os.environ``, with a
    case-insensitive lookup; an unset name stays literal.
    """
    effective = os.environ if environ is None else environ
    return Path(_percent_expanded(_home_expanded(template), effective))


def _object_of(value: jsonio.JSON | None) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: the recursive `JSON` alias loses its type arguments.
    return cast("Mapping[str, jsonio.JSON]", value)


def _home_expanded(template: str) -> str:
    """Return ``template`` with a bare ``~`` or leading ``~/`` expanded."""
    if template == "~":
        return str(Path.home())
    if template.startswith("~/"):
        return str(Path.home() / template.removeprefix("~/"))
    return template


def _percent_expanded(template: str, environ: Mapping[str, str]) -> str:
    """Return ``template`` with each set ``%NAME%`` replaced by its value.

    The lookup folds names to case so ``%LOCALAPPDATA%`` and ``%localappdata%``
    resolve alike, and an unset name stays literal.
    """
    folded = {name.casefold(): value for name, value in environ.items()}

    def _replace(matched: re.Match[str]) -> str:
        """Return the variable's value, or the whole match when it is unset."""
        return folded.get(matched.group(1).casefold(), matched.group(0))

    return _PERCENT.sub(_replace, template)

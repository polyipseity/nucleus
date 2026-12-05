"""Typed views over the mutable lockfile document the updaters rewrite.

The shell kept the lockfile as jq's text and rewrote one key at a time. This
module keeps the same single in-memory document and exposes the narrow views a
pin lookup needs, so no updater writes the file and the whole update reaches
disk in one atomic step.
"""

import json
from collections.abc import Mapping
from typing import cast

from nucleus.core.jsonio import JSON
from nucleus_update import console

"""Public API of this module."""
__all__ = ("Object", "as_object", "as_text", "deep", "member", "section")


type Object = dict[str, JSON]


def as_object(value: JSON) -> Object | None:
    """Return ``value`` as a mutable object, or ``None`` when it is not a mapping."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias drops the type
    # arguments of its `Mapping` member, so name the shape just proved. A
    # parsed JSON object is always a mutable `dict`.
    return cast("Object", value)


def section(document: Object, name: str) -> Object:
    """Return the object stored under ``name``, creating it when absent."""
    existing = document.get(name)
    if existing is None:
        created: Object = {}
        document[name] = created
        return created
    found = as_object(existing)
    if found is None:
        raise console.UpdateError(f"lockfile section '{name}' is not an object")
    return found


def member(value: JSON, key: str) -> JSON:
    """Return ``value[key]`` for a mapping, or ``None`` for anything else."""
    mapping = as_object(value)
    if mapping is None:
        return None
    return mapping.get(key)


def deep(document: Object, *names: str) -> Object | None:
    """Return the object at the dotted ``names`` path, or ``None`` when absent."""
    value: JSON = document
    for name in names:
        parent = as_object(value)
        if parent is None:
            return None
        value = parent.get(name)
    return as_object(value)


def as_text(value: JSON) -> str:
    """Render ``value`` the way ``jq -r`` printed it, and ``""`` for null."""
    match value:
        case None:
            return ""
        case str():
            return value
        case bool():
            return "true" if value else "false"
        case int() | float():
            return str(value)
        case _:
            return json.dumps(value, separators=(",", ":"))

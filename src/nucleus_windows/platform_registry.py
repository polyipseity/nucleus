"""Host and platform keys read from the shared registry.

``host-platform-registry.json`` is the single source of truth for which host
maps to which platform and which platform flags are set. The PowerShell module
read it three different ways; this reads it once and answers both questions
from the same parsed document.

A host or platform the registry does not name is an error, because guessing one
would silently apply another host's policy. A flags entry that is absent is
``False``, matching the PowerShell comment that explains why: a missing flag is
an answer, not a fault.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

"""Public API of this module."""
__all__ = ("RegistryError", "host_key", "platform_for_host", "platform_flag")

"""The JSON object type the registry parses into."""
JSONObject = dict[str, object]


class RegistryError(LookupError):
    """The registry does not name the host or platform asked about."""


def host_key(environ: Mapping[str, str]) -> str:
    """Return the canonical host name, preferring the override.

    An override that is present but blank is ignored, matching the PowerShell
    whitespace test: a half-set environment variable must not rename the host.
    """
    override = environ.get("NUCLEUS_HOST", "")
    if override.strip():
        return override
    return "Windows"


def _object_of(value: object, source: str) -> JSONObject:
    """Narrow a parsed JSON value to an object, naming ``source`` when it is not."""
    if not isinstance(value, dict):
        raise RegistryError(f"{source} is not a JSON object")
    return cast(JSONObject, value)


def _entry(document: JSONObject, section: str, key: str, subject: str) -> JSONObject:
    """Return ``document[section][key]`` as an object, or raise naming ``subject``."""
    entries = _object_of(document.get(section), f"the '{section}' section")
    if key not in entries:
        raise RegistryError(f"unknown {subject} '{key}'")
    return _object_of(entries[key], f"{subject} '{key}'")


def _load(registry_path: Path) -> JSONObject:
    """Read the registry document, naming the file on any parse failure."""
    return _object_of(
        json.loads(registry_path.read_text(encoding="utf-8")), str(registry_path)
    )


def platform_for_host(registry_path: Path, host_name: str) -> str:
    """Return the platform key ``host_name`` maps to in the registry."""
    entry = _entry(_load(registry_path), "hosts", host_name, "host")
    platform = entry.get("platform")
    if not isinstance(platform, str):
        raise RegistryError(f"host '{host_name}' carries no platform")
    return platform


def platform_flag(registry_path: Path, host_name: str, flag: str) -> bool:
    """Return whether ``flag`` is set for ``host_name``'s platform.

    A platform entry without a flags map, or without this flag, answers
    ``False`` rather than raising: callers ask about optional capabilities.
    """
    document = _load(registry_path)
    platform = platform_for_host(registry_path, host_name)
    entry = _entry(document, "platforms", platform, "platform")
    flags = entry.get("flags")
    if not isinstance(flags, dict):
        return False
    return bool(cast(JSONObject, flags).get(flag, False))

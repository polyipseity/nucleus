"""Versioned event schema identities, URNs, log mapping, and render columns."""

import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from nucleus.core import identity
from nucleus_logs import console

"""Public API of this module."""
__all__ = (
    "EXPECTED_SCHEMAS",
    "PLAIN_LOG_INTEGRATIONS",
    "PLAIN_LOG_LABELS",
    "SCHEMA_DIR",
    "SCHEMA_VERSIONS",
    "expected_schema_for_log",
    "integration_for_log",
    "parse_urn",
    "plain_log_for_integration",
    "plain_log_label",
    "render_columns",
    "schema_id_for",
    "schema_path",
    "urn_for",
)

"""The directory that holds the packaged versioned schemas."""
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"

"""The current version of each schema namespace."""
SCHEMA_VERSIONS: Mapping[str, int] = MappingProxyType(
    {
        "harness": 1,
        "shell.completions": 1,
        "shell.git-hook-installation": 1,
        "shell.icloud": 1,
    }
)

"""The exact event log identities and the schema key each one carries."""
EXPECTED_SCHEMAS: Mapping[str, str] = MappingProxyType(
    {
        "harness.events": "harness.v1",
        "shell-completions.events": "shell.completions.v1",
        "shell-git-hook-installation.events": "shell.git-hook-installation.v1",
        "shell-iCloud.events": "shell.icloud.v1",
    }
)

"""The exact plain log identities and the integration key each one carries."""
PLAIN_LOG_INTEGRATIONS: Mapping[str, str] = MappingProxyType(
    {
        "shell-completions": "completions",
        "shell-git-hook-installation": "git-hook-installation",
        "shell-iCloud": "iCloud",
        "shell-shell": "shell",
    }
)

"""The display label each plain integration prints before its level word."""
PLAIN_LOG_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "completions": "completions",
        "git-hook-installation": identity.GIT_HOOKS.name,
        "iCloud": "iCloud",
        "shell": identity.SHELL.name,
    }
)

"""The schema URN shape every versioned event schema carries."""
_URN = re.compile(
    r"urn:nucleus:schemas:event:(?P<namespace>[A-Za-z0-9.-]+):v(?P<version>[0-9]+)"
)

"""The columns each discriminated variant renders as text."""
_COLUMNS: Mapping[str, Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "harness.v1": MappingProxyType(
            {
                "approval": ("timestamp", "kind", "id", "decision", "summary"),
                "filter": ("timestamp", "kind", "id", "decision", "summary"),
                "label": ("timestamp", "kind", "id", "decision", "summary"),
                "notify": ("timestamp", "kind", "id", "decision", "summary"),
            }
        ),
        "shell.completions.v1": MappingProxyType(
            {
                "deployment": ("timestamp", "kind", "target", "outcome", "message"),
                "generation": ("timestamp", "kind", "target", "outcome", "message"),
            }
        ),
        "shell.git-hook-installation.v1": MappingProxyType(
            {
                "attempt": ("timestamp", "kind", "repo", "outcome", "message"),
                "skip": ("timestamp", "kind", "repo", "reason"),
            }
        ),
        "shell.icloud.v1": MappingProxyType(
            {
                "scan": (
                    "timestamp",
                    "kind",
                    "phase",
                    "roots",
                    "scanned",
                    "changed",
                    "unchanged",
                    "errors",
                ),
                "target": ("timestamp", "kind", "path", "outcome", "message"),
            }
        ),
    }
)


def urn_for(namespace: str, version: int) -> str:
    """Return the schema URN for ``namespace`` at ``version``."""
    return f"urn:nucleus:schemas:event:{namespace}:v{version}"


def schema_id_for(namespace: str, version: int) -> str:
    """Return the registry key for ``namespace`` at ``version``."""
    return f"{namespace}.v{version}"


def schema_path(namespace: str, version: int) -> Path:
    """Return the packaged schema file for ``namespace`` at ``version``."""
    return SCHEMA_DIR / f"{namespace}.v{version}.schema.json"


def parse_urn(value: str) -> tuple[str, int] | None:
    """Parse a schema URN into ``(namespace, version)``, or ``None`` for a foreign form."""
    match = _URN.fullmatch(value)
    if match is None:
        return None
    namespace = match.group("namespace")
    version = match.group("version")
    if not isinstance(namespace, str) or not isinstance(version, str):
        return None
    return namespace, int(version)


def expected_schema_for_log(log_name: str) -> str | None:
    """Return the schema key an event log identity carries, or ``None``."""
    return EXPECTED_SCHEMAS.get(log_name)


def integration_for_log(log_name: str) -> str | None:
    """Return the integration key a plain log identity carries, or ``None``."""
    return PLAIN_LOG_INTEGRATIONS.get(log_name)


def plain_log_for_integration(integration: str) -> str | None:
    """Return the plain log identity for ``integration``, or ``None``."""
    for log_name, known in PLAIN_LOG_INTEGRATIONS.items():
        if known == integration:
            return log_name
    return None


def plain_log_label(integration: str) -> str | None:
    """Return the display label ``integration`` prints, or ``None``."""
    return PLAIN_LOG_LABELS.get(integration)


def render_columns(schema_id: str) -> Mapping[str, tuple[str, ...]]:
    """Return each variant's text columns for ``schema_id``.

    Raises:
        console.LogsError: When ``schema_id`` names no registered schema.
    """
    columns = _COLUMNS.get(schema_id)
    if columns is None:
        raise console.LogsError(f"unknown schema id '{schema_id}'")
    return columns

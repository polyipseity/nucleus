"""The ``endpoint`` subcommand: report the registered service endpoints.

Endpoints come from the services registry, not from hard-coded addresses, so the
proxy and gateway topology can change without touching this command.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_ai import console, document

"""Public API of this module."""
__all__ = ("run",)

"""The services whose network entries this command reports, in printed order."""
_SERVICES = ("ollama", "litellm")

"""The dash separator under the endpoint table."""
_RULE = 70


@dataclass(frozen=True, slots=True)
class Options:
    """The ``endpoint`` flags, with the defaults."""

    as_json: bool = False


def run(parsed: Parsed, *, registry: Path) -> int:
    """Run one endpoint pass and return its exit code."""
    options = Options(as_json=core_cli.flag(parsed, "json"))
    if not registry.is_file():
        raise console.AiError(f"services registry not found at {registry}")
    services = document.read_services(registry)
    if options.as_json:
        sys.stdout.write(document.compact(_document(services)))
        return 0
    _write_table(services)
    return 0


def _document(services: document.Services) -> JSON:
    """Return the compact JSON document naming both networks."""
    return {service: services.network(service) for service in _SERVICES}


def _write_table(services: document.Services) -> None:
    """Print one row per network entry, skipping a service with no network."""
    lines = [
        f"{'Service':<10} {'Key':<10} {'Endpoint'}",
        "-" * _RULE,
    ]
    for service in _SERVICES:
        for key, url in services.endpoints(service):
            lines.append(f"{service:<10} {key:<10} {url}")
    sys.stdout.write("\n".join(lines) + "\n")

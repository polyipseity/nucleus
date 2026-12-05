"""The ``endpoint`` subcommand: report the registered service endpoints.

Endpoints come from the services registry, not from hard-coded addresses, so the
proxy and gateway topology can change without touching this command.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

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
    """The ``endpoint`` flags, with the shell's defaults."""

    as_json: bool = False


def run(arguments: Sequence[str], *, registry: Path) -> int:
    """Run one endpoint pass and return its exit code."""
    options = _parse(arguments)
    if not registry.is_file():
        raise console.AiError(f"services registry not found at {registry}")
    services = document.read_services(registry)
    if options.as_json:
        sys.stdout.write(document.compact(_document(services)))
        return 0
    _write_table(services)
    return 0


def _parse(arguments: Sequence[str]) -> Options:
    """Return the options ``arguments`` name, refusing what the shell refused."""
    options = Options()
    for token in arguments:
        if token == "--json":
            options = replace(options, as_json=True)
        else:
            raise console.AiError(
                f"endpoint: unsupported argument '{token}'", usage=True
            )
    return options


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

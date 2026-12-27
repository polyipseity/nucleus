"""``endpoint``: the declared network endpoints of one registry service.

The subcommand reads the registry directly rather than the host-filtered view,
because endpoint documentation is useful for a service this host omits.
"""

import json
from collections.abc import Mapping

from nucleus.core import cli as core_cli
from nucleus.core import jsonio
from nucleus_svc import console, context

"""Public API of this module."""
__all__ = ("run",)


def run(document: Mapping[str, jsonio.JSON], parsed: core_cli.Parsed) -> int:
    """Print one endpoint, every endpoint, or their names."""
    service_name = core_cli.value(parsed, "service")
    endpoint_name = core_cli.value(parsed, "name") if "name" in parsed.values else ""
    listing = core_cli.flag(parsed, "list_endpoints")
    service = context.object_of(document.get(service_name))
    if service is None:
        raise console.SvcError(f"unknown service: {service_name}")
    network = context.object_of(service.get("network"))
    if network is None or not network:
        raise console.SvcError(f"{service_name} — no network endpoints defined")
    if listing:
        for name in sorted(network):
            print(name)
        return 0
    if endpoint_name:
        endpoint = context.object_of(network.get(endpoint_name))
        if endpoint is None:
            raise console.SvcError(
                f'{service_name} — endpoint "{endpoint_name}" not found'
            )
        _pretty(endpoint)
        return 0
    _pretty(dict(network))
    return 0


def _pretty(value: jsonio.JSON) -> None:
    """Print ``value`` as two-space indented JSON."""
    print(json.dumps(value, indent=2, ensure_ascii=False))

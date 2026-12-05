"""``endpoint``: the declared network endpoints of one registry service.

This mirrors ``do_endpoint`` in ``scripts/svc.sh``. The subcommand reads the
registry directly rather than the host-filtered view, because endpoint
documentation is useful for a service this host omits.
"""

import json
from collections.abc import Mapping, Sequence

from nucleus.core import jsonio
from nucleus_svc import console, context

"""Public API of this module."""
__all__ = ("run",)


def run(document: Mapping[str, jsonio.JSON], names: Sequence[str]) -> int:
    """Print one endpoint, every endpoint, or their names."""
    listing = False
    if names and names[0] == "--list-endpoints":
        listing = True
        service_name = names[1] if len(names) > 1 else ""
        endpoint_name = ""
    elif len(names) > 1 and names[1] == "--list-endpoints":
        listing = True
        service_name = names[0]
        endpoint_name = ""
    else:
        service_name = names[0] if names else ""
        endpoint_name = names[1] if len(names) > 1 else ""
    if not service_name:
        raise console.SvcError("missing service name for endpoint")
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
    """Print ``value`` with jq's two-space indentation."""
    print(json.dumps(value, indent=2, ensure_ascii=False))

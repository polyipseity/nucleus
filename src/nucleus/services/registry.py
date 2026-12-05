"""The service record, its registration, validation, and lookup."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nucleus.core.context import Context

# WHY: `status.py` collects over this registry, so a runtime import of the
# record would close the import cycle; the field annotation only needs the type.
if TYPE_CHECKING:
    from nucleus.services.status import ServiceStatus

"""Public API of this module."""
__all__ = ("Service", "register", "registered", "run_service")


@dataclass(frozen=True, slots=True)
class Service:
    """One service: its identity, its foreground entry, and its status report."""

    name: str
    run: Callable[[Context], int] | None
    status: Callable[[Context], "ServiceStatus"]


"""Every service registered so far, in registration order."""
_SERVICES: list[Service] = []

"""The name a service may carry: runs of ASCII lowercase letters or digits joined by single hyphens."""
# WHY: a leading or trailing hyphen reads as an option to a conventional flag
# parser, and a lone `-` collides with the stdin convention, so a hyphen must
# join two runs rather than stand alone.
_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def register(
    *,
    name: str,
    run: Callable[[Context], int] | None = None,
    status: Callable[[Context], "ServiceStatus"],
) -> Service:
    """Validate ``name``, record the service, and return the record.

    Validation runs before the record joins the registry, so a rejected
    registration leaves it exactly as it was. A duplicate name, an empty name,
    or a name that is not a single lowercase token of letters and digits, with
    hyphens only joining two runs, raises ``ValueError``.
    """
    _validate(name)
    service = Service(name=name, run=run, status=status)
    _SERVICES.append(service)
    return service


def registered() -> tuple[Service, ...]:
    """Return every registered service, ordered by name."""
    return tuple(sorted(_SERVICES, key=lambda service: service.name))


def run_service(name: str, context: Context) -> int:
    """Run the service ``name`` in the foreground and return its exit code unchanged.

    ``KeyError`` names an unknown service. ``ValueError`` names a service with
    no foreground entry, which the supervisor entry point cannot reach at all.
    """
    service = _find(name)
    run = service.run
    if run is None:
        raise ValueError(f"service {name!r} has no foreground entry")
    return run(context)


def _validate(name: str) -> None:
    """Raise ``ValueError`` when a declaration cannot join the registry."""
    if not name:
        raise ValueError("service name must not be empty")
    if _NAME_PATTERN.fullmatch(name) is None:
        raise ValueError(
            f"service name {name!r} must be a single lowercase token of letters "
            "and digits, with hyphens only joining two runs"
        )
    if any(service.name == name for service in _SERVICES):
        raise ValueError(f"duplicate service name {name!r}")


def _find(name: str) -> Service:
    """Return the service registered under ``name``, or raise ``KeyError`` naming it."""
    for service in _SERVICES:
        if service.name == name:
            return service
    raise KeyError(f"unknown service {name!r}")

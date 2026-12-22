"""The service status record and the collector that reports every service."""

from dataclasses import dataclass
from enum import StrEnum

from nucleus.core.context import Context
from nucleus.services.registry import Service, registered

"""Public API of this module."""
__all__ = ("ServiceState", "ServiceStatus", "all_statuses")


class ServiceState(StrEnum):
    """The state a service reports about itself."""

    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    """One service's reported state and the free-form detail that explains it."""

    name: str
    state: ServiceState
    detail: str = ""


def all_statuses(context: Context) -> tuple[ServiceStatus, ...]:
    """Return every registered service's status, ordered by name.

    A ``status`` callable that raises does not abort the collection: its failure
    becomes ``ServiceState.UNKNOWN`` with the exception's message as the detail,
    so one broken service never hides the others. An exception raised without a
    message contributes its type name instead, so the detail is never blank.
    """
    return tuple(_status_of(service, context) for service in registered())


def _status_of(service: Service, context: Context) -> ServiceStatus:
    """Return ``service``'s own status, degrading a failure to ``UNKNOWN``."""
    # WHY: `nucleus svc list` must still report the healthy services when one
    # status callable is broken, so the failure becomes data, never an abort.
    try:
        return service.status(context)
    except Exception as error:  # noqa: BLE001
        message = str(error)
        return ServiceStatus(
            name=service.name,
            state=ServiceState.UNKNOWN,
            detail=message if message else type(error).__name__,
        )

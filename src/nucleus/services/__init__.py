"""The service registry: the record, its registration, and status collection."""

from nucleus.services.registry import Service, register, registered, run_service
from nucleus.services.status import ServiceState, ServiceStatus, all_statuses

"""Public API of this module."""
__all__ = (
    "Service",
    "ServiceState",
    "ServiceStatus",
    "all_statuses",
    "register",
    "registered",
    "run_service",
)

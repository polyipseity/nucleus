"""Behavioural tests for `nucleus.services.status`."""

from pathlib import Path

import pytest

from nucleus.core.context import Context
from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots
from nucleus.services import registry
from nucleus.services.registry import register
from nucleus.services.status import ServiceState, ServiceStatus, all_statuses

"""Public API of this test module (empty)."""
__all__ = ()

"""Root paths that exist only as text, so no test touches the filesystem."""
_ROOTS = Roots(user=Path("/nucleus/user"), system=Path("/nucleus/system"))


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test from an empty registration list."""
    monkeypatch.setattr(registry, "_SERVICES", [])


def _context() -> Context:
    """Return a context for a fixed host and roots."""
    return Context(host=Host.MACOS, roots=_ROOTS, values={})


def test_service_state_reports_the_stable_tokens() -> None:
    """The reported state values are the tokens a caller parses, not Python names."""
    assert [state.value for state in ServiceState] == [
        "running",
        "stopped",
        "failed",
        "unknown",
    ]


def test_service_status_defaults_the_detail_to_empty() -> None:
    """A status with nothing to explain carries no detail text."""
    status = ServiceStatus(name="probe", state=ServiceState.RUNNING)
    assert status.detail == ""


def test_all_statuses_is_empty_when_nothing_is_registered() -> None:
    """An empty registry collects nothing, in order."""
    assert all_statuses(_context()) == ()


def test_all_statuses_collects_in_name_order() -> None:
    """Statuses come back sorted by name, not by registration order."""

    def running(context: Context) -> ServiceStatus:
        """Report the service registered as ``alpha`` running."""
        return ServiceStatus(name="alpha", state=ServiceState.RUNNING)

    def failed(context: Context) -> ServiceStatus:
        """Report the service registered as ``middle`` failed."""
        return ServiceStatus(name="middle", state=ServiceState.FAILED)

    def stopped(context: Context) -> ServiceStatus:
        """Report the service registered as ``zeta`` stopped."""
        return ServiceStatus(name="zeta", state=ServiceState.STOPPED)

    register(name="zeta", status=stopped)
    register(name="alpha", status=running)
    register(name="middle", status=failed)
    assert [status.state for status in all_statuses(_context())] == [
        ServiceState.RUNNING,
        ServiceState.FAILED,
        ServiceState.STOPPED,
    ]


def test_all_statuses_returns_what_each_callable_reported() -> None:
    """The collector forwards each report unchanged instead of rebuilding it."""

    def status(context: Context) -> ServiceStatus:
        """Report a running service under its registered name."""
        return ServiceStatus(name="alpha", state=ServiceState.RUNNING)

    register(name="alpha", status=status)
    assert all_statuses(_context()) == (
        ServiceStatus(name="alpha", state=ServiceState.RUNNING),
    )


def test_all_statuses_degrades_one_failure_without_hiding_the_others() -> None:
    """A status callable that raises becomes UNKNOWN while the rest still report."""

    def broken(context: Context) -> ServiceStatus:
        """Raise the way a service with a broken status probe would."""
        raise RuntimeError("probe exploded")

    def running(context: Context) -> ServiceStatus:
        """Report a running service, so a sibling failure must not swallow it."""
        return ServiceStatus(name="running", state=ServiceState.RUNNING)

    def stopped(context: Context) -> ServiceStatus:
        """Report a stopped service that follows the broken one in name order."""
        return ServiceStatus(name="stopped", state=ServiceState.STOPPED)

    register(name="broken", status=broken)
    register(name="running", status=running)
    register(name="stopped", status=stopped)
    assert all_statuses(_context()) == (
        ServiceStatus(
            name="broken", state=ServiceState.UNKNOWN, detail="probe exploded"
        ),
        ServiceStatus(name="running", state=ServiceState.RUNNING),
        ServiceStatus(name="stopped", state=ServiceState.STOPPED),
    )


def test_all_statuses_passes_the_context_to_every_status() -> None:
    """Each service inspects the same shared context object."""
    seen: list[Context] = []

    def recording(context: Context) -> ServiceStatus:
        """Remember the context and report a running service."""
        seen.append(context)
        return ServiceStatus(name="recording", state=ServiceState.RUNNING)

    register(name="alpha", status=recording)
    register(name="zeta", status=recording)
    context = _context()
    all_statuses(context)
    assert seen == [context, context]


def test_all_statuses_names_the_exception_type_when_it_has_no_message() -> None:
    """An exception raised without a message still leaves an explanatory detail."""

    def broken(context: Context) -> ServiceStatus:
        """Raise a bare failure, the way a library assertion often does."""
        raise RuntimeError

    register(name="broken", status=broken)
    assert all_statuses(_context()) == (
        ServiceStatus(name="broken", state=ServiceState.UNKNOWN, detail="RuntimeError"),
    )


def test_all_statuses_does_not_degrade_an_interrupt() -> None:
    """A ``KeyboardInterrupt`` is the operator stopping the run, not a broken service."""

    def interrupted(context: Context) -> ServiceStatus:
        """Raise the signal a ``Ctrl-C`` delivers to the process."""
        raise KeyboardInterrupt

    register(name="interrupted", status=interrupted)
    with pytest.raises(KeyboardInterrupt):
        all_statuses(_context())

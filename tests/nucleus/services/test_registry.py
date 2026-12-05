"""Behavioural tests for `nucleus.services.registry`."""

from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core.context import Context
from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots
from nucleus.services import registry
from nucleus.services.registry import Service, register, registered, run_service
from nucleus.services.status import ServiceState, ServiceStatus

"""Public API of this test module (empty)."""
__all__ = ()

"""Root paths that exist only as text, so no test touches the filesystem."""
_ROOTS = Roots(user=Path("/nucleus/user"), system=Path("/nucleus/system"))

"""The module-level list as imported, before any fixture replaced it."""
_IMPORTED_SERVICES = registry._SERVICES


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test from an empty registration list."""
    monkeypatch.setattr(registry, "_SERVICES", [])


def _context() -> Context:
    """Return a context for a fixed host and roots."""
    return Context(host=Host.MACOS, roots=_ROOTS, values={})


def _reporting(name: str, state: ServiceState) -> Callable[[Context], ServiceStatus]:
    """Return a status callable that reports ``state`` under ``name``."""

    def status(context: Context) -> ServiceStatus:
        """Report the state captured when the callable was built."""
        return ServiceStatus(name=name, state=state)

    return status


def _succeed(context: Context) -> int:
    """Return success for a service that does nothing."""
    return 0


def test_register_returns_the_record_and_keeps_every_field() -> None:
    """A bare registration reaches the registry unchanged and comes back as the handle."""
    status = _reporting("probe", ServiceState.RUNNING)
    service = register(name="probe", run=_succeed, status=status)
    assert service == Service(name="probe", run=_succeed, status=status)
    assert registered() == (service,)


def test_register_records_a_service_without_a_foreground_entry() -> None:
    """A daemon-only service declares a status report and no foreground entry."""
    service = register(name="daemon", status=_reporting("daemon", ServiceState.RUNNING))
    assert service.run is None
    assert registered() == (service,)


def test_registered_orders_by_name_not_registration_order() -> None:
    """A later registration with an earlier name sorts before the earlier ones."""
    register(name="zeta", status=_reporting("zeta", ServiceState.STOPPED))
    register(name="alpha", status=_reporting("alpha", ServiceState.RUNNING))
    register(name="middle", status=_reporting("middle", ServiceState.FAILED))
    assert [service.name for service in registered()] == ["alpha", "middle", "zeta"]


def test_registered_is_empty_before_any_registration() -> None:
    """The fixture hands every test a registry with nothing in it."""
    assert registered() == ()


def test_register_rejects_a_duplicate_name() -> None:
    """Two services cannot share a name, and the second is not recorded."""
    register(
        name="duplicate",
        run=_succeed,
        status=_reporting("duplicate", ServiceState.RUNNING),
    )
    with pytest.raises(ValueError, match="duplicate service name"):
        register(
            name="duplicate",
            status=_reporting("duplicate", ServiceState.STOPPED),
        )
    (kept,) = registered()
    assert kept.run is _succeed


def test_register_rejects_an_empty_name() -> None:
    """A service without a name cannot be selected or reported."""
    with pytest.raises(ValueError, match="must not be empty"):
        register(name="", status=_reporting("", ServiceState.RUNNING))
    assert registered() == ()


@pytest.mark.parametrize(
    "name",
    [
        "Jellyfin",
        "jelly fin",
        "jelly_fin",
        "jelly.fin",
        "jelly/fin",
        "jelly fin\t",
        "-foo",
        "foo-",
        "-",
        "--",
        "a--b",
    ],
)
def test_register_rejects_a_name_that_is_not_a_lowercase_token(name: str) -> None:
    """Only lowercase letters, digits, and joining hyphens can spell a service name."""
    with pytest.raises(ValueError, match="lowercase token"):
        register(name=name, status=_reporting(name, ServiceState.RUNNING))
    assert registered() == ()


def test_register_keeps_a_digits_and_hyphens_name() -> None:
    """Digits and hyphens are part of the allowed alphabet."""
    register(name="caddy-2024", status=_reporting("caddy-2024", ServiceState.RUNNING))
    assert [service.name for service in registered()] == ["caddy-2024"]


def test_register_keeps_a_two_part_name() -> None:
    """A hyphen joining two runs of letters is a valid service name."""
    register(
        name="campfire-heartbeat",
        status=_reporting("campfire-heartbeat", ServiceState.RUNNING),
    )
    assert [service.name for service in registered()] == ["campfire-heartbeat"]


def test_run_service_returns_the_services_exit_code() -> None:
    """The registry reports what the service returned, not a code of its own."""

    def fail(context: Context) -> int:
        """Fail with a code no caller mistake uses."""
        return 7

    register(
        name="failing", run=fail, status=_reporting("failing", ServiceState.FAILED)
    )
    assert run_service("failing", _context()) == 7


def test_run_service_hands_the_context_to_the_service() -> None:
    """The service runs against the caller's shared context, not a copy."""
    seen: list[Context] = []

    def record(context: Context) -> int:
        """Remember the context and report success."""
        seen.append(context)
        return 0

    register(
        name="recorder", run=record, status=_reporting("recorder", ServiceState.RUNNING)
    )
    context = _context()
    assert run_service("recorder", context) == 0
    assert seen == [context]


def test_run_service_rejects_an_unknown_name() -> None:
    """An unknown name is a lookup failure that names the service."""
    with pytest.raises(KeyError) as caught:
        run_service("missing", _context())
    assert "unknown service" in str(caught.value)
    assert "missing" in str(caught.value)


def test_run_service_rejects_a_service_without_a_foreground_entry() -> None:
    """A daemon-only service is unreachable from the foreground entry point."""
    register(name="daemon", status=_reporting("daemon", ServiceState.RUNNING))
    with pytest.raises(ValueError) as caught:
        run_service("daemon", _context())
    assert "no foreground entry" in str(caught.value)
    assert "daemon" in str(caught.value)


def test_registration_state_does_not_leak_between_tests() -> None:
    """Every test registers into a fresh list, so no earlier record survives."""
    assert registry._SERVICES is not _IMPORTED_SERVICES
    assert registered() == ()
    register(name="leak-probe", status=_reporting("leak-probe", ServiceState.RUNNING))
    assert [service.name for service in registered()] == ["leak-probe"]

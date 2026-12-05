"""Behavioural tests for `nucleus.core.steps.registry`."""

import pytest

from nucleus.core.context import Context
from nucleus.core.platform_ import Host
from nucleus.core.steps import registry
from nucleus.core.steps.registry import Mode, Scope, Step, register, registered

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test from an empty registration list."""
    monkeypatch.setattr(registry, "_STEPS", [])


def _succeed(context: Context) -> int:
    """Return success for a step that does nothing."""
    return 0


def test_register_returns_the_function_and_stores_the_defaults() -> None:
    """A bare registration keeps the callable and every defaulted field."""
    decorated = register(id="probe", number=1, name="Probe")(_succeed)
    assert decorated is _succeed
    assert registered() == (
        Step(
            id="probe",
            number=1,
            name="Probe",
            platform=None,
            mode=Mode.ANY,
            requires=None,
            timeout_multiplier=1.0,
            timeout_scope=Scope.ANY,
            run=_succeed,
        ),
    )


def test_register_keeps_every_declared_field() -> None:
    """A fully declared registration reaches the record unchanged."""
    register(
        id="declared",
        number=5,
        name="Declared",
        platform=Host.LINUX,
        mode=Mode.SCOPED,
        requires="nix",
        timeout_multiplier=2.5,
        timeout_scope=Scope.DARWIN,
    )(_succeed)
    (step,) = registered()
    assert step.platform is Host.LINUX
    assert step.mode is Mode.SCOPED
    assert step.requires == "nix"
    assert step.timeout_multiplier == 2.5
    assert step.timeout_scope is Scope.DARWIN


def test_registered_orders_by_number_not_registration_order() -> None:
    """A later registration with a smaller number sorts before the earlier ones."""
    register(id="third", number=3, name="Third")(_succeed)
    register(id="first", number=1, name="First")(_succeed)
    register(id="second", number=2, name="Second")(_succeed)
    assert [step.id for step in registered()] == ["first", "second", "third"]


def test_register_rejects_a_duplicate_id() -> None:
    """Two steps cannot share a handle, and the second is not recorded."""
    register(id="duplicate", number=1, name="First")(_succeed)
    with pytest.raises(ValueError, match="duplicate step id"):
        register(id="duplicate", number=2, name="Second")(_succeed)
    assert len(registered()) == 1


def test_register_rejects_a_duplicate_number() -> None:
    """Two steps cannot share a number, and the second is not recorded."""
    register(id="first", number=1, name="First")(_succeed)
    with pytest.raises(ValueError, match="duplicate step number"):
        register(id="second", number=1, name="Second")(_succeed)
    assert len(registered()) == 1


@pytest.mark.parametrize("multiplier", [0.0, -1.0])
def test_register_rejects_a_non_positive_multiplier(multiplier: float) -> None:
    """A multiplier of zero or less can never hold a deadline, so registration fails."""
    with pytest.raises(ValueError, match="timeout multiplier"):
        register(id="probe", number=1, name="Probe", timeout_multiplier=multiplier)(
            _succeed
        )
    assert registered() == ()


def test_register_rejects_an_empty_id() -> None:
    """A step without a handle cannot be selected or reported."""
    with pytest.raises(ValueError, match="id"):
        register(id="", number=1, name="Probe")(_succeed)
    assert registered() == ()


def test_register_rejects_an_empty_name() -> None:
    """A step without a name cannot be reported to the operator."""
    with pytest.raises(ValueError, match="name"):
        register(id="probe", number=1, name="")(_succeed)
    assert registered() == ()

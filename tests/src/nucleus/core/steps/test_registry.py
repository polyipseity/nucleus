"""Behavioural tests for `nucleus.core.steps.registry`."""

import pytest

from nucleus.core.platform_ import Host
from nucleus.core.steps.registry import (
    Mode,
    Registry,
    Scope,
    Step,
)

"""Public API of this test module (empty)."""
__all__ = ()


def _succeed(_context: object, _paths: tuple[str, ...]) -> int:
    """Return success for a step that does nothing."""
    return 0


def _step(
    number: int = 1,
    *,
    step_id: str = "probe",
    name: str = "probe step",
    mode: Mode = Mode.ANY,
    requires: tuple[str, ...] = (),
    multiplier: float = 1.0,
    scope: Scope = Scope.ANY,
    platform: Host | None = None,
    tools: tuple[str, ...] = (),
) -> Step[object]:
    """Return one record with every defaulted field left alone."""
    return Step(
        number=number,
        name=name,
        run=_succeed,
        id=step_id,
        mode=mode,
        requires=requires,
        multiplier=multiplier,
        scope=scope,
        platform=platform,
        tools=tools,
    )


def test_register_keeps_every_defaulted_field() -> None:
    """A bare record reaches the table with the defaults a command relies on."""
    registry: Registry[object] = Registry()
    registry.register(_step())
    assert registry.registered() == (
        Step(
            number=1,
            name="probe step",
            run=_succeed,
            id="probe",
            mode=Mode.ANY,
            requires=(),
            multiplier=1.0,
            scope=Scope.ANY,
            platform=None,
            tools=(),
            prepare=None,
        ),
    )


def test_register_keeps_every_declared_field() -> None:
    """A fully declared record is not rewritten on the way in."""
    registry: Registry[object] = Registry()
    registry.register(
        _step(
            number=5,
            step_id="declared",
            name="declared step",
            mode=Mode.SCOPED,
            requires=("nix",),
            multiplier=2.5,
            scope=Scope.DARWIN,
            platform=Host.LINUX,
            tools=("nix",),
        )
    )
    (step,) = registry.registered()
    assert step.id == "declared"
    assert step.mode is Mode.SCOPED
    assert step.requires == ("nix",)
    assert step.multiplier == 2.5
    assert step.scope is Scope.DARWIN
    assert step.platform is Host.LINUX
    assert step.tools == ("nix",)


def test_registered_orders_by_number_not_registration_order() -> None:
    """A later registration with a smaller number sorts before the earlier ones."""
    registry: Registry[object] = Registry()
    registry.register(_step(3, step_id="third"))
    registry.register(_step(1, step_id="first"))
    registry.register(_step(2, step_id="second"))
    assert [step.id for step in registry.registered()] == ["first", "second", "third"]


def test_register_rejects_a_duplicate_id() -> None:
    """Two steps cannot share a handle, and the second is not recorded."""
    registry: Registry[object] = Registry()
    registry.register(_step(1, step_id="duplicate"))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_step(2, step_id="duplicate"))
    assert len(registry.registered()) == 1


def test_register_rejects_a_duplicate_number() -> None:
    """Two steps cannot share a number, and the second is not recorded."""
    registry: Registry[object] = Registry()
    registry.register(_step(1, step_id="first"))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(_step(1, step_id="second"))
    assert len(registry.registered()) == 1


def test_register_rejects_an_empty_id() -> None:
    """Every step carries a kebab id, so an empty one cannot register."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="id"):
        registry.register(_step(step_id=""))
    assert registry.registered() == ()


def test_register_rejects_a_name_outside_the_display_grammar() -> None:
    """A Title Case name breaks the display-name grammar and cannot register."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="display name"):
        registry.register(_step(name="Probe Check"))
    assert registry.registered() == ()


@pytest.mark.parametrize("multiplier", [0.0, -1.0])
def test_register_rejects_a_non_positive_multiplier(multiplier: float) -> None:
    """A multiplier of zero or less can never hold a deadline, so registration fails."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="multiplier"):
        registry.register(_step(multiplier=multiplier))
    assert registry.registered() == ()


def test_register_rejects_a_digit_in_the_id() -> None:
    """A step id stays a word so a number and an id never read alike."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="digit"):
        registry.register(_step(step_id="step1"))
    assert registry.registered() == ()


def test_register_rejects_an_empty_name() -> None:
    """A step without a name cannot be reported to the operator."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="name"):
        registry.register(_step(name=""))
    assert registry.registered() == ()


@pytest.mark.parametrize("number", [0, 100])
def test_register_rejects_a_number_outside_two_digits(number: int) -> None:
    """The two-digit number is the step's whole identity in a header."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="1-99"):
        registry.register(_step(number))
    assert registry.registered() == ()


def test_register_rejects_an_unknown_prerequisite() -> None:
    """A prerequisite the runner cannot evaluate is a declaration mistake."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="requires token"):
        registry.register(_step(requires=("gpu",)))
    assert registry.registered() == ()


def test_register_validates_every_declared_prerequisite() -> None:
    """A tuple of tokens is checked token by token, not only its first."""
    registry: Registry[object] = Registry()
    with pytest.raises(ValueError, match="unknown requires token 'gpu'"):
        registry.register(_step(requires=("nix", "gpu")))
    assert registry.registered() == ()

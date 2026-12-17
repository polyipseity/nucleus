"""Behavioural tests for `nucleus.core.result`."""

from dataclasses import FrozenInstanceError

import pytest

from nucleus.core.result import Err, Ok, is_ok, unwrap

"""Public API of this test module (empty)."""
__all__ = ()


def test_ok_holds_its_value() -> None:
    """An `Ok` exposes the value it was built with."""
    assert Ok(42).value == 42


def test_err_holds_its_error() -> None:
    """An `Err` exposes the error it was built with."""
    assert Err("boom").error == "boom"


def test_is_ok_distinguishes_the_two_cases() -> None:
    """`is_ok` is true only for an `Ok`."""
    assert is_ok(Ok("value"))
    assert not is_ok(Err("boom"))


def test_unwrap_returns_the_ok_value() -> None:
    """`unwrap` yields the payload of an `Ok`."""
    assert unwrap(Ok(["a", "b"])) == ["a", "b"]


def test_unwrap_raises_value_error_carrying_the_err_error() -> None:
    """`unwrap` turns an `Err` into a `ValueError` that keeps the original error."""
    error = KeyError("missing")
    with pytest.raises(ValueError) as raised:
        unwrap(Err(error))
    assert raised.value.args[0] is error


def test_results_compare_by_class_and_payload() -> None:
    """Equal payloads of the same case compare equal, and the cases never match."""
    assert Ok(1) == Ok(1)
    assert Err(1) == Err(1)
    assert Ok(1) != Err(1)


def test_results_are_immutable() -> None:
    """Construction freezes the payload, so a result cannot be rewritten in place."""
    result = Ok(1)
    attribute = "value"
    with pytest.raises(FrozenInstanceError):
        setattr(result, attribute, 2)

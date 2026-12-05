"""Tests that the flag table agrees with the completion spec.

``src/modules/completions/nucleus-cli-spec.json`` is the data shells complete
from and is not packaged with the wheel, so ``nucleus.core.flags`` carries its
own copy. These tests are the proof that the copy has not drifted.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import jsonio
from nucleus.core.flags import COMMAND_FLAGS, COMMAND_SUMMARIES, FLAGS
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()

"""The completion spec, which lives at the repository root and is not packaged."""
_SPEC_PATH = (
    Path(__file__).parents[3]
    / "src"
    / "modules"
    / "completions"
    / "nucleus-cli-spec.json"
)

"""The heartbeat app the plan retires as a supervised service, so it is not a command.

Its flags stay in ``FLAGS`` because the spec names them; no command honours
them, so passing one is a usage error.
"""
_RETIRED_APP = "camilladsp-heartbeat"


def _object(value: JSON, *, where: str) -> Mapping[str, JSON]:
    """Return ``value`` as a JSON object, raising when the spec holds something else."""
    if not isinstance(value, Mapping):
        raise TypeError(f"{where}: expected an object")
    # WHY: narrowing the recursive `JSON` alias drops the type arguments of its
    # `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON, *, where: str) -> Sequence[JSON]:
    """Return ``value`` as a JSON array, raising when the spec holds something else."""
    if not isinstance(value, list):
        raise TypeError(f"{where}: expected an array")
    # WHY: ``isinstance`` against ``list`` keeps the element type unknown, because
    # the ``Sequence`` member of `JSON` says nothing about what a list holds.
    return cast("Sequence[JSON]", value)


def _text(value: JSON, *, where: str) -> str:
    """Return ``value`` as JSON text, raising when the spec holds something else."""
    if not isinstance(value, str):
        raise TypeError(f"{where}: expected a string")
    return value


def _optional_text(value: JSON | None, *, where: str) -> str | None:
    """Return ``value`` as JSON text or ``None`` when the spec omits the key."""
    if value is None:
        return None
    return _text(value, where=where)


def _flag(value: JSON) -> bool:
    """Return ``value`` as a JSON boolean, raising when the spec holds something else."""
    if not isinstance(value, bool):
        raise TypeError("takesValue: expected a boolean")
    return value


def _apps() -> Sequence[Mapping[str, JSON]]:
    """Return every app object in the completion spec."""
    spec = _object(jsonio.read(_SPEC_PATH), where=str(_SPEC_PATH))
    return tuple(
        _object(app, where="apps[]") for app in _array(spec["apps"], where="apps")
    )


def _global_flags(app: Mapping[str, JSON]) -> Sequence[Mapping[str, JSON]]:
    """Return the app-level flags ``app`` declares."""
    return tuple(
        _object(flag, where="globalFlags[]")
        for flag in _array(app["globalFlags"], where="globalFlags")
    )


def _name(app: Mapping[str, JSON]) -> str:
    """Return the app name."""
    return _text(app["name"], where="apps[].name")


def _long(declared: Mapping[str, JSON]) -> str:
    """Return the flag's long name, with its leading dashes."""
    return _text(declared["long"], where="globalFlags[].long")


def _choices(declared: Mapping[str, JSON]) -> tuple[str, ...]:
    """Return the flag's completion choices, empty when it declares none."""
    if "choices" not in declared:
        return ()
    return tuple(
        _text(choice, where="choices[]")
        for choice in _array(declared["choices"], where="choices")
    )


def test_every_command_is_a_spec_app() -> None:
    """``COMMAND_FLAGS`` names exactly the spec apps that are still commands."""
    apps = {_name(app) for app in _apps()}
    assert set(COMMAND_FLAGS) == apps - {_RETIRED_APP}
    assert len(COMMAND_FLAGS) == 13


def test_command_flags_match_the_spec_global_flags() -> None:
    """Each command honours exactly the app-level flags the spec gives it."""
    apps = {_name(app): app for app in _apps()}
    for command, honoured in COMMAND_FLAGS.items():
        assert command in apps, f"'{command}' is not in the completion spec"
        declared = frozenset(
            _long(flag).removeprefix("--") for flag in _global_flags(apps[command])
        )
        assert honoured == declared, command


def test_command_summaries_match_the_spec() -> None:
    """``--help`` summarises each command exactly as the spec does."""
    apps = {_name(app): app for app in _apps()}
    assert set(COMMAND_SUMMARIES) == set(COMMAND_FLAGS)
    for command, summary in COMMAND_SUMMARIES.items():
        assert summary == _text(apps[command]["summary"], where="apps[].summary")


def test_only_the_retired_app_leaves_flags_unhonoured() -> None:
    """A flag no command honours is one the retired app declares.

    ``--help`` is a member of both sets; subtracting the honoured keys keeps
    the comparison honest if a command ever stops declaring it.
    """
    apps = {_name(app): app for app in _apps()}
    honoured = frozenset(key for keys in COMMAND_FLAGS.values() for key in keys)
    retired = frozenset(
        _long(flag).removeprefix("--") for flag in _global_flags(apps[_RETIRED_APP])
    )
    assert frozenset(FLAGS) - honoured == retired - honoured


def test_flags_cover_every_long_name_the_spec_names() -> None:
    """``FLAGS`` holds every long name in the spec, keyed without the dashes."""
    declared = {_long(flag) for app in _apps() for flag in _global_flags(app)}
    assert {flag.long for flag in FLAGS.values()} == declared
    assert {flag.long.removeprefix("--") for flag in FLAGS.values()} == set(FLAGS)


def test_flag_attributes_match_a_spec_declaration() -> None:
    """Every field of a ``Flag`` matches one of the declarations the spec holds.

    A flag declared differently by two apps cannot match both, so the table is
    checked against the set of declarations rather than requiring one spelling.
    """
    occurrences: dict[str, list[Mapping[str, JSON]]] = {}
    for app in _apps():
        for declared in _global_flags(app):
            occurrences.setdefault(_long(declared), []).append(declared)
    for key, flag in FLAGS.items():
        declared = occurrences[flag.long]
        assert key == flag.long.removeprefix("--"), flag.long
        assert flag.takes_value in {_flag(item["takesValue"]) for item in declared}, (
            flag.long
        )
        assert flag.short in {
            _optional_text(item.get("short"), where="short") for item in declared
        }, flag.long
        assert flag.description in {
            _text(item["description"], where="description") for item in declared
        }, flag.long
        assert flag.choices in {_choices(item) for item in declared}, flag.long


@pytest.mark.parametrize("key", sorted(FLAGS))
def test_flag_names_are_unique_and_well_formed(key: str) -> None:
    """A table key never repeats dashes and a short name is one letter."""
    flag = FLAGS[key]
    assert flag.long == f"--{key}"
    if flag.short is not None:
        assert len(flag.short) == 2
        assert flag.short.startswith("-")
    assert bool(flag.choices) in (False, flag.takes_value)

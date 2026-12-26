"""Tests for the per-group flag grammar, one case per flag."""

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus_logs import cli, options

"""Public API of this test module (empty)."""
__all__ = ()


def _options(args: tuple[str, ...]) -> options.Options:
    """Parse one logs invocation and translate it to the options structure."""
    parsed = core_cli.parse_invocation(
        cli.COMMAND_SPEC, Invocation("logs", args, frozenset(), {})
    )
    return options.from_parsed(parsed, scope="user")


@pytest.mark.parametrize(
    ("args", "field"),
    (
        (("tail", "app", "--lines", "3"), "lines"),
        (("show", "app", "--since", "2024"), "since"),
        (("show", "app", "--kind", "label"), "kind"),
        (("show", "app", "--harness", "pi"), "harness"),
        (("show", "app", "--scope", "system"), "scope"),
    ),
)
def test_value_flags(args: tuple[str, ...], field: str) -> None:
    """Each value flag writes its own field and keeps the log name."""
    parsed = _options(args)
    value = args[args.index(args[2]) + 1] if False else args[-1]
    assert getattr(parsed, field) == value
    assert parsed.name == "app"


@pytest.mark.parametrize(
    ("args", "field"),
    (
        (("append", "app", "--dry-run"), "dry_run"),
        (("show", "app", "--json"), "as_json"),
    ),
)
def test_boolean_flags(args: tuple[str, ...], field: str) -> None:
    """Each boolean flag turns its field on."""
    assert getattr(_options(args), field) is True


def test_defaults() -> None:
    """A group keeps its defaults for everything unset."""
    parsed = _options(("tail", "app"))
    assert parsed.lines == "10"
    assert parsed.since == ""
    assert parsed.as_json is False
    assert parsed.dry_run is False


@pytest.mark.parametrize(
    ("args", "field", "value"),
    (
        (("label", "one", "correct", "--note", "text"), "note", "text"),
        (("label", "one", "correct", "--log", "app"), "label_log", "app"),
        (("label", "one", "correct", "--dry-run"), "dry_run", True),
    ),
)
def test_label_flags(args: tuple[str, ...], field: str, value: object) -> None:
    """Each label flag writes its own field."""
    assert getattr(_options(args), field) == value


def test_label_positionals() -> None:
    """The id and the verdict land in their own fields, in order."""
    parsed = _options(("label", "one", "false-deny", "--note", "why"))
    assert parsed.label_id == "one"
    assert parsed.label_verdict == "false-deny"
    assert parsed.note == "why"


@pytest.mark.parametrize(
    ("args", "field", "value"),
    (
        (("gc", "--scope", "system"), "scope", "system"),
        (("gc", "--max-size", "2048"), "max_size", "2048"),
        (("gc", "--max-files", "2"), "max_files", "2"),
        (("gc", "--compress", "false"), "compress", "false"),
        (("gc", "--expiry", "3d"), "expiry", "3d"),
        (("stats", "--log", "app"), "name", "app"),
    ),
)
def test_control_value_flags(args: tuple[str, ...], field: str, value: str) -> None:
    """Each value flag of a control group writes its own field."""
    assert getattr(_options(args), field) == value


@pytest.mark.parametrize(
    ("args", "field"),
    ((("stats", "--json"), "as_json"), (("rotate", "--dry-run"), "dry_run")),
)
def test_control_boolean_flags(args: tuple[str, ...], field: str) -> None:
    """Each boolean flag of a control group turns its field on."""
    assert getattr(_options(args), field) is True


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (("show", "app", "--bogus"), "unknown option"),
        (("label", "one", "correct", "--scope", "user"), "unknown option"),
        (("rotate", "stray"), "unexpected argument"),
        (("show", "app", "--lines"), "unknown option"),
        (("rotate", "--scope"), "--scope needs a value"),
        (("label", "one", "correct", "--note"), "--note needs a value"),
        (("show", "app", "--scope", "bogus"), "must be one of: user, system"),
    ),
)
def test_refusals(args: tuple[str, ...], message: str) -> None:
    """A group refuses what it does not act on."""
    with pytest.raises(core_cli.UsageError, match=message):
        _options(args)

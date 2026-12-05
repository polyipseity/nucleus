"""Tests for the per-group flag grammar, one case per flag."""

from collections.abc import Callable

import pytest

from nucleus_logs import console, options

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.mark.parametrize(
    ("flag", "value", "field"),
    (
        ("--lines", "3", "lines"),
        ("--since", "2024", "since"),
        ("--kind", "label", "kind"),
        ("--harness", "pi", "harness"),
        ("--scope", "system", "scope"),
    ),
)
def test_named_value_flags(flag: str, value: str, field: str) -> None:
    """Each value flag of ``append``/``show``/``tail`` writes its own field."""
    parsed = options.named("show", ["app", flag, value], scope="user")
    assert getattr(parsed, field) == value
    assert parsed.name == "app"


@pytest.mark.parametrize(
    ("flag", "field"), (("--json", "as_json"), ("--dry-run", "dry_run"))
)
def test_named_boolean_flags(flag: str, field: str) -> None:
    """Each boolean flag of the named group turns its field on."""
    parsed = options.named("append", ["app", flag], scope="user")
    assert getattr(parsed, field) is True


def test_named_defaults() -> None:
    """The named group keeps the shell's defaults for everything unset."""
    parsed = options.named("tail", ["app"], scope="user")
    assert parsed.lines == "10"
    assert parsed.since == ""
    assert parsed.as_json is False
    assert parsed.dry_run is False


@pytest.mark.parametrize(
    ("flag", "field"),
    (
        ("--note", "note"),
        ("--log", "label_log"),
        ("--dry-run", "dry_run"),
    ),
)
def test_label_flags(flag: str, field: str) -> None:
    """Each label flag writes its own field."""
    value = "correct" if field == "dry_run" else "text"
    arguments = (
        ["one", "correct", flag]
        if field == "dry_run"
        else ["one", "correct", flag, value]
    )
    parsed = options.label(arguments)
    assert getattr(parsed, field) == (True if field == "dry_run" else value)


def test_label_positionals() -> None:
    """The id and the verdict land in their own fields, in order."""
    parsed = options.label(["one", "false-deny", "--note", "why"])
    assert parsed.label_id == "one"
    assert parsed.label_verdict == "false-deny"
    assert parsed.note == "why"


@pytest.mark.parametrize(
    ("flag", "value", "field"),
    (
        ("--scope", "system", "scope"),
        ("--max-size", "2048", "max_size"),
        ("--max-files", "2", "max_files"),
        ("--compress", "false", "compress"),
        ("--expiry", "3d", "expiry"),
        ("--log", "app", "name"),
    ),
)
def test_control_value_flags(flag: str, value: str, field: str) -> None:
    """Each value flag of the control group writes its own field."""
    parsed = options.control("rotate", [flag, value], scope="user")
    assert getattr(parsed, field) == value


@pytest.mark.parametrize(
    ("flag", "field"), (("--json", "as_json"), ("--dry-run", "dry_run"))
)
def test_control_boolean_flags(flag: str, field: str) -> None:
    """Each boolean flag of the control group turns its field on."""
    parsed = options.control("stats", [flag], scope="user")
    assert getattr(parsed, field) is True


def test_scope_only_accepts_json_and_overrides_the_scope() -> None:
    """``--list-logs`` takes one scope and treats ``--json`` as a no-op."""
    assert options.scope_only(["--json"], scope="user") == "user"
    assert options.scope_only(["--scope", "system"], scope="user") == "system"


@pytest.mark.parametrize(
    ("call", "message"),
    (
        (
            lambda: options.named("show", ["app", "--bogus"], scope="user"),
            "unsupported",
        ),
        (lambda: options.label(["one", "correct", "--scope", "user"]), "unsupported"),
        (lambda: options.control("rotate", ["stray"], scope="user"), "positional"),
        (lambda: options.scope_only(["stray"], scope="user"), "unsupported"),
        (lambda: options.named("show", ["app", "--lines"], scope="user"), "value"),
        (lambda: options.control("rotate", ["--scope"], scope="user"), "value"),
        (lambda: options.label(["one", "correct", "--note"]), "value"),
    ),
)
def test_refusals(call: Callable[[], object], message: str) -> None:
    """A group refuses what it does not act on, with the shell's wording."""
    with pytest.raises(console.LogsError, match=message):
        call()

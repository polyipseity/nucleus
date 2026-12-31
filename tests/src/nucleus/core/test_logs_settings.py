"""Tests for the logging-default reader the commands share, and the run-log cap."""

import json
import re
from pathlib import Path

import pytest

from nucleus.core import logs_settings

"""Public API of this test module (empty)."""
__all__ = ()

"""The size default a temporary logging schema carries."""
_SIZE = 4096

"""The built-in budget every run log stops growing at."""
_BUILT_IN = 10_000_000

"""The checkout this test file belongs to, which ships the real schema."""
_REPOSITORY = Path(__file__).resolve().parents[4]

"""The rotation fallback the command passes when no checkout resolves."""
_FALLBACK = "10000000"

"""The one module that owns the rotation size, and so may spell it."""
_OWNER = "src/nucleus/core/logs_settings.py"

"""A ten-million literal, bounded so a longer number cannot match as a substring."""
_ROTATION_SIZE = re.compile(r"(?<![\d_])10_?000_?000(?![\d_])")


def _schema_file(root: Path) -> Path:
    """Return the logging schema path inside ``root``."""
    return root / "src" / "nucleus_svc" / "services.schema.json"


def _schema(root: Path, properties: dict[str, object]) -> Path:
    """Write a checkout whose logging entry carries ``properties`` and return it."""
    schema = _schema_file(root)
    schema.parent.mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    document: dict[str, object] = {
        "definitions": {"loggingEntry": {"properties": properties}}
    }
    schema.write_text(json.dumps(document), encoding="utf-8")
    return root


def _checkout(root: Path, size: object = _SIZE) -> Path:
    """Return a temporary checkout whose logging size default is ``size``."""
    properties: dict[str, object] = {
        "compress": {"default": True},
        "maxFiles": {"default": 4},
        "maxSize": {"default": size},
    }
    return _schema(root, properties)


def test_the_cap_is_the_built_in_budget_whatever_the_schema_says(
    tmp_path: Path,
) -> None:
    """A small or a raised rotation threshold leaves the run-log cap alone."""
    small = _checkout(tmp_path / "small")
    raised = _checkout(tmp_path / "raised", _BUILT_IN + _SIZE)
    assert logs_settings.run_log_limit() == _BUILT_IN
    # WHY the rotation reads beside it: the threshold still comes from the schema,
    # so the two numbers are independent rather than one of them being ignored.
    assert logs_settings.logging_default(small, "maxSize", _FALLBACK) == str(_SIZE)
    assert logs_settings.logging_default(raised, "maxSize", _FALLBACK) == str(
        _BUILT_IN + _SIZE
    )


def test_the_shipped_schema_carries_the_rotation_size_default() -> None:
    """The real schema's size default is the one the rotation threshold reads."""
    schema = _REPOSITORY / "src" / "nucleus_svc" / "services.schema.json"
    document = json.loads(schema.read_text(encoding="utf-8"))
    properties = document["definitions"]["loggingEntry"]["properties"]
    shipped = properties["maxSize"]["default"]
    assert logs_settings.logging_default(_REPOSITORY, "maxSize", "") == str(shipped)


def test_a_degraded_read_warns_under_the_command_that_asked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The reader warns under the command that asked it instead of always ``logs``."""
    assert (
        logs_settings.logging_default(None, "maxSize", _FALLBACK, "apply") == _FALLBACK
    )
    assert capsys.readouterr().err == (
        "apply: warning: repo root unresolvable, using the built-in maxSize default"
        " 10000000\n"
    )


def test_a_missing_schema_warns_and_keeps_the_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout without the schema warns once and keeps the fallback."""
    root = tmp_path / "repo"
    (root / "src" / "nucleus_svc").mkdir(parents=True)
    (root / "src" / "flake.nix").touch()
    assert logs_settings.logging_default(root, "maxSize", _FALLBACK) == _FALLBACK
    assert capsys.readouterr().err == (
        "logs: warning: services.schema.json not found, using the built-in maxSize"
        " default 10000000\n"
    )


def test_an_unreadable_schema_warns_and_keeps_the_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A schema that is not JSON warns and keeps the fallback instead of crashing."""
    root = _checkout(tmp_path / "repo")
    _schema_file(root).write_text("{not json", encoding="utf-8")
    assert logs_settings.logging_default(root, "maxSize", _FALLBACK) == _FALLBACK
    assert capsys.readouterr().err.startswith(
        "logs: warning: services.schema.json is unreadable"
    )


def test_a_schema_without_the_size_default_warns_and_keeps_the_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A logging entry that names no size default warns instead of staying silent."""
    root = _schema(tmp_path / "repo", {"maxFiles": {"default": 4}})
    assert logs_settings.logging_default(root, "maxSize", _FALLBACK) == _FALLBACK
    assert capsys.readouterr().err == (
        "logs: warning: services.schema.json has no maxSize default, using the"
        " built-in default 10000000\n"
    )


def test_a_strict_read_raises_where_the_tolerant_read_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each fault the tolerant mode warns about stops the strict mode instead."""
    missing = tmp_path / "missing"
    (missing / "src" / "nucleus_svc").mkdir(parents=True)
    (missing / "src" / "flake.nix").touch()
    unreadable = _checkout(tmp_path / "unreadable")
    _schema_file(unreadable).write_text("{not json", encoding="utf-8")
    defaultless = _schema(tmp_path / "defaultless", {"maxFiles": {"default": 4}})
    for root in (None, missing, unreadable, defaultless):
        assert logs_settings.logging_default(root, "maxSize", _FALLBACK) == _FALLBACK
        with pytest.raises(logs_settings.LoggingDefaultError):
            logs_settings.logging_default(root, "maxSize", _FALLBACK, strict=True)
    assert capsys.readouterr().err.count("logs: warning:") == 4


@pytest.mark.parametrize("value", [None, False])
def test_a_null_or_false_default_means_the_fallback_in_both_modes(
    value: object, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A schema that deliberately carries no threshold falls back even under strict."""
    root = _checkout(tmp_path / "repo", value)
    assert logs_settings.logging_default(root, "maxSize", _FALLBACK) == _FALLBACK
    assert (
        logs_settings.logging_default(root, "maxSize", _FALLBACK, strict=True)
        == _FALLBACK
    )
    assert capsys.readouterr().err.count("logs: warning:") == 2


@pytest.mark.parametrize("strict", [False, True])
def test_a_non_scalar_default_raises_in_both_modes(
    strict: bool, tmp_path: Path
) -> None:
    """A default the rotation flag cannot be passed as raises whatever the mode."""
    root = _checkout(tmp_path / "repo", ["big"])
    with pytest.raises(logs_settings.LoggingDefaultError):
        logs_settings.logging_default(root, "maxSize", _FALLBACK, strict=strict)


def test_no_other_module_spells_the_rotation_size() -> None:
    """The rotation size is spelled once, in the one module that owns it."""
    offenders = [
        path.relative_to(_REPOSITORY).as_posix()
        for path in sorted((_REPOSITORY / "src").rglob("*.py"))
        if path.relative_to(_REPOSITORY).as_posix() != _OWNER
        and _ROTATION_SIZE.search(path.read_text(encoding="utf-8")) is not None
    ]
    assert offenders == []

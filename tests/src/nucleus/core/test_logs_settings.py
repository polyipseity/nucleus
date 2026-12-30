"""Tests for the logging-default reader the commands share, and the run-log cap."""

import json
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


def _schema(root: Path, properties: dict[str, object]) -> Path:
    """Write a checkout whose logging entry carries ``properties`` and return it."""
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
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
        "apply: warning: repo root unresolvable; using the built-in maxSize default"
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
        "logs: warning: services.schema.json not found; using the built-in maxSize"
        " default 10000000\n"
    )


def test_an_unreadable_schema_warns_and_keeps_the_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A schema that is not JSON warns and keeps the fallback instead of crashing."""
    root = _checkout(tmp_path / "repo")
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    schema.write_text("{not json", encoding="utf-8")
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
        "logs: warning: services.schema.json has no maxSize default; using the"
        " built-in default 10000000\n"
    )

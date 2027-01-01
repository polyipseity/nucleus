"""Tests for step 16: log event fixtures against their versioned schemas."""

import shutil
from pathlib import Path

import pytest

from nucleus_check.checks import log_event_schemas
from tests.scripts_support import REPO_ROOT
from tests.src.nucleus_check.checks._steps import make_context, stub_run

"""Public API of this module (empty)."""
__all__ = ()

"""The schema directory copied into a temporary repository for failure cases."""
_SCHEMAS = REPO_ROOT / "src" / "nucleus_logs" / "schemas"

"""The fixture directory copied into a temporary repository for failure cases."""
_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "log-schemas"


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _repository(root: Path) -> Path:
    """Copy the log event schemas and fixtures into ``root`` as a small repository."""
    schemas = root / "src" / "nucleus_logs" / "schemas"
    fixtures = root / "tests" / "fixtures" / "log-schemas"
    shutil.copytree(_SCHEMAS, schemas)
    shutil.copytree(_FIXTURES, fixtures)
    return root


def test_step_16_validates_the_live_schemas_and_fixtures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every packaged schema and fixture line validates and each schema is meta-valid."""
    context = make_context(tmp_path, number=16, repo_root=REPO_ROOT)

    code = log_event_schemas.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert "log event schema validation passed." in captured.out
    assert "error:" not in captured.err


def test_step_16_reports_a_missing_checker_without_starting_a_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No ``check-jsonschema`` on PATH fails the step and spawns nothing."""
    monkeypatch.setattr(log_event_schemas.shutil, "which", lambda _name: None)
    calls = stub_run(monkeypatch)
    context = make_context(tmp_path, number=16)

    code = log_event_schemas.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert calls == []
    assert captured.out == ""
    assert captured.err == (
        "check[16 log event schema validation]: error: check-jsonschema is required "
        "but was not found in PATH\n"
    )


def test_step_16_fails_on_a_malformed_fixture_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fixture line that violates its schema fails the step."""
    root = _repository(tmp_path / "repo")
    fixture = root / "tests" / "fixtures" / "log-schemas" / "shell.icloud.v1.jsonl"
    fixture.write_text(
        '{"$schema":"urn:nucleus:schemas:event:shell.icloud:v1","kind":"target",'
        '"outcome":"changed","timestamp":"2026-12-29T00:00:00Z"}\n',
        encoding="utf-8",
    )
    context = make_context(tmp_path, number=16, repo_root=root)

    code = log_event_schemas.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert "log event schema validation failed" in captured.err
    assert "log event schema validation passed." not in captured.out

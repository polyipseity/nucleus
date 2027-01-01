"""Tests for step 07: pairing each data file with its schema and validating it."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus.core.jsonio import JSON
from nucleus_check.checks import schema_validation
from tests.src.nucleus_check.checks._steps import completed, make_context, stub_run

"""Public API of this test module (empty)."""
__all__ = ()

"""The keyword options one recorded child was started with."""
type _Options = dict[str, Mapping[str, str] | Path | str | float | bool | None]


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(root: Path, name: str, document: JSON) -> Path:
    """Write one JSON document under ``root`` and return its path."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _github(root: Path) -> None:
    """Write the two files the builtin schema runs always see."""
    (root / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    (root / ".github" / "workflows" / "ci.yml").write_text(
        "name: CI\n", encoding="utf-8"
    )
    (root / ".github" / "dependabot.yml").write_text("version: 2\n", encoding="utf-8")


def test_step_07_validates_one_batch_per_distinct_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two files sharing a schema travel in one batch, and each schema runs once."""
    _github(tmp_path)
    beta = _write(
        tmp_path, "src/nucleus/beta.json", {"$schema": "./beta.schema.json", "a": "x"}
    )
    alpha = _write(
        tmp_path, "src/nucleus/alpha.json", {"$schema": "./beta.schema.json", "a": "y"}
    )
    gamma = _write(
        tmp_path, "src/nucleus/gamma.json", {"$schema": "./gamma.schema.json"}
    )
    options: list[_Options] = []
    calls = stub_run(
        monkeypatch,
        *[completed(stdout="ok -- validation done\n") for _ in range(4)],
        options=options,
    )
    context = make_context(
        tmp_path,
        number=7,
        cached_json_paths=(
            "src/nucleus/alpha.json",
            "src/nucleus/beta.json",
            "src/nucleus/gamma.json",
        ),
    )

    code = schema_validation.run(context, ())

    modules = tmp_path / "src" / "nucleus"
    captured = capsys.readouterr()
    assert code == 0
    assert calls[0] == (
        "check-jsonschema",
        "--schemafile",
        str(modules / "beta.schema.json"),
        str(alpha),
        str(beta),
    )
    assert calls[1] == (
        "check-jsonschema",
        "--schemafile",
        str(modules / "gamma.schema.json"),
        str(gamma),
    )
    assert calls[2] == (
        "check-jsonschema",
        "--builtin-schema",
        "vendor.github-workflows",
        str(tmp_path / ".github" / "workflows" / "ci.yml"),
    )
    assert calls[3] == (
        "check-jsonschema",
        "--builtin-schema",
        "vendor.dependabot",
        str(tmp_path / ".github" / "dependabot.yml"),
    )
    assert options[0]["display"] == stream.Display.LIVE
    assert options[0]["label"] == "check[07 schema validation for JSON and YAML]"
    assert captured.out.count("ok -- validation done") == 4
    assert captured.out.endswith(
        "check[07 schema validation for JSON and YAML]: schema validation passed.\n"
    )
    assert captured.err == ""


def test_step_07_names_the_file_without_a_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A data file that declares no schema is an error naming that file."""
    _github(tmp_path)
    _write(tmp_path, "src/nucleus/broken.json", {"a": 1})
    stub_run(monkeypatch, completed(), completed())
    context = make_context(tmp_path, number=7, has_args=True)

    code = schema_validation.run(context, ("src/nucleus/broken.json",))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        f"check[07 schema validation for JSON and YAML]: error: Missing $schema in "
        f"{Path('src/nucleus/broken.json')}\n"
        "check[07 schema validation for JSON and YAML]: error: schema validation failed, error count 1\n"
    )


def test_step_07_rejects_an_empty_schema_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A present but empty ``$schema`` is invalid rather than satisfied."""
    _github(tmp_path)
    _write(tmp_path, "src/nucleus/empty.json", {"$schema": ""})
    stub_run(monkeypatch, completed(), completed())
    context = make_context(tmp_path, number=7, has_args=True)

    code = schema_validation.run(context, ("src/nucleus/empty.json",))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        f"check[07 schema validation for JSON and YAML]: error: Invalid $schema in "
        f"{Path('src/nucleus/empty.json')}: must be a non-empty string\n"
        "check[07 schema validation for JSON and YAML]: error: schema validation failed, error count 1\n"
    )


def test_step_07_names_a_whole_tree_file_relative_to_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whole-tree run reports the checkout-relative path, not an absolute one."""
    _github(tmp_path)
    _write(tmp_path, "src/nucleus/broken.json", {"a": 1})
    stub_run(monkeypatch, completed(), completed())
    context = make_context(
        tmp_path, number=7, cached_json_paths=("src/nucleus/broken.json",)
    )

    code = schema_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert f"Missing $schema in {Path('src/nucleus/broken.json')}\n" in captured.err
    assert str(tmp_path) not in captured.err


def test_step_07_counts_a_failed_validator_batch_and_reports_its_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero validator is one error, and its own diagnostics stream as lines.

    The two builtin runs happen on every invocation, so a ``.github`` fixture with
    no data files makes the first of them the batch that fails.
    """
    _github(tmp_path)
    calls = stub_run(
        monkeypatch,
        completed(1, stderr="::error::Schema validation failed\n"),
        completed(stdout="ok -- validation done\n"),
    )
    context = make_context(tmp_path, number=7)

    code = schema_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert len(calls) == 2
    assert calls[0][:3] == (
        "check-jsonschema",
        "--builtin-schema",
        "vendor.github-workflows",
    )
    assert captured.err == (
        "check[07 schema validation for JSON and YAML]: ::error::Schema validation failed\n"
        "check[07 schema validation for JSON and YAML]: error: schema validation failed, error count 1\n"
    )
    assert "ok -- validation done\n" in captured.out
    assert "schema validation passed." not in captured.out


def test_step_07_never_fetches_a_remote_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An ``https`` schema is not fetched: the run stays offline but still passes."""
    _github(tmp_path)
    _write(
        tmp_path,
        "src/nucleus/remote.json",
        {"$schema": "https://example.invalid/schema.json"},
    )
    calls = stub_run(monkeypatch, completed(), completed())
    context = make_context(tmp_path, number=7, has_args=True)

    code = schema_validation.run(context, ("src/nucleus/remote.json",))

    captured = capsys.readouterr()
    assert code == 0
    assert [call[1] for call in calls] == [
        "--builtin-schema",
        "--builtin-schema",
    ]
    assert captured.err == ""


def test_step_07_drops_an_exempt_file_from_a_scoped_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A scoped external-format file owes no schema and is not validated."""
    _github(tmp_path)
    settings = _write(
        tmp_path, "src/users/me/cursor/settings.json", {"editor.fontSize": 12}
    )
    calls = stub_run(monkeypatch, completed(), completed())
    context = make_context(tmp_path, number=7, has_args=True)

    code = schema_validation.run(context, (str(settings.relative_to(tmp_path)),))

    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 2
    assert captured.err == ""


def test_step_07_still_validates_an_exempt_file_that_names_a_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The presence rule exempts the file, but a schema it names is still checked."""
    _github(tmp_path)
    settings = _write(
        tmp_path,
        "src/users/me/cursor/settings.json",
        {"$schema": "./cursor.schema.json"},
    )
    calls = stub_run(
        monkeypatch,
        completed(stdout="ok -- validation done\n"),
        completed(stdout="ok -- validation done\n"),
        completed(stdout="ok -- validation done\n"),
    )
    context = make_context(
        tmp_path,
        number=7,
        cached_json_paths=(str(settings.relative_to(tmp_path)),),
    )

    code = schema_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert calls[0] == (
        "check-jsonschema",
        "--schemafile",
        str(tmp_path / "src" / "users" / "me" / "cursor" / "cursor.schema.json"),
        str(settings),
    )
    assert captured.err == ""


def test_the_app_registry_approval_text_carries_no_parentheses_or_semicolons() -> None:
    """Manual approval instructions are one clean line, and Chrome Remote is manual."""
    root = Path(__file__).resolve().parents[4]
    document = json.loads(
        (root / "src/nucleus_integrations/apps.json").read_text(encoding="utf-8")
    )
    chrome = document["Chrome Remote Desktop Host"]["hosts"]["MacBook"]
    assert chrome["kind"] == "manual"
    assert "autostartEnabled" not in chrome
    for name, entry in document.items():
        if name.startswith("$"):
            continue
        for host_name, host in entry.get("hosts", {}).items():
            if not isinstance(host, dict):
                continue
            text = host.get("approvalInstructions", "")
            assert "(" not in text, (name, host_name)
            assert ";" not in text, (name, host_name)

"""Tests for step 05: lockfile section overlap and allowlist justification."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core.jsonio import JSON
from nucleus_check.checks import lockfile_validation
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(root: Path, name: str, document: JSON) -> None:
    """Write one lockfile document under ``root``'s lockfile directory."""
    path = root / "src" / "lockfiles" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def _allowlist(root: Path, entries: Mapping[str, JSON] | None = None) -> None:
    """Write a valid allowlist, or the entries a test needs instead."""
    if entries is None:
        entries = {
            "$schema": "./lifecycle-allowlist.schema.json",
            "@tobilu/qmd": "Required: postinstall compiles native modules.",
        }
    _write(root, "lifecycle-allowlist.json", entries)


def test_step_05_passes_a_lockfile_whose_sections_share_no_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Distinct package names in two sections and a justified allowlist pass."""
    _write(
        tmp_path,
        "lockfile.json",
        {"$schema": "./lockfile.schema.json", "bun": {"qmd": "1.0.0"}, "uv": {}},
    )
    _allowlist(tmp_path)
    context = make_context(tmp_path, number=5)

    code = lockfile_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "check[05 Lockfile validation]: lockfile.json consistency: no overlapping packages "
        "across sections\n"
        "check[05 Lockfile validation]: lifecycle-allowlist.json: valid (entry count: 2)\n"
        "check[05 Lockfile validation]: lockfile.json validation passed\n"
    )
    assert captured.err == ""


def test_step_05_names_both_sections_that_share_a_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package in two sections fails, and each line names its section."""
    _write(
        tmp_path,
        "lockfile.json",
        {
            "$schema": "./lockfile.schema.json",
            "bun": {"shared": "1"},
            "uv": {"shared": "2"},
        },
    )
    _allowlist(tmp_path)
    context = make_context(tmp_path, number=5)

    code = lockfile_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        'check[05 Lockfile validation]: error: ERROR: package "shared" appears in both bun\n'
        'check[05 Lockfile validation]: error: ERROR: package "shared" appears in both uv\n'
        "check[05 Lockfile validation]: error: lockfile.json has 1 overlapping package(s) "
        "across sections\n"
    )
    assert (
        captured.out
        == "check[05 Lockfile validation]: lifecycle-allowlist.json: valid (entry count: 2)\n"
    )


def test_step_05_treats_one_identifier_in_two_editor_sections_as_expected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cursor and VS Code are both VS Code editors, so a shared ID is not an overlap."""
    _write(
        tmp_path,
        "lockfile.json",
        {
            "$schema": "./lockfile.schema.json",
            "suggestions": {
                "cursor": {"ms-python.python": "1"},
                "vscode": {"ms-python.python": "1"},
            },
        },
    )
    _allowlist(tmp_path)
    context = make_context(tmp_path, number=5)

    code = lockfile_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert "no overlapping packages across sections" in captured.out


def test_step_05_names_the_allowlist_field_without_a_justification(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty or non-string justification fails, naming its key."""
    _write(tmp_path, "lockfile.json", {"$schema": "./lockfile.schema.json"})
    _allowlist(tmp_path, {"empty": "", "number": 3})
    context = make_context(tmp_path, number=5)

    code = lockfile_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        'check[05 Lockfile validation]: error: WARNING: lifecycle-allowlist.json: "empty" has '
        "empty or non-string justification\n"
        'check[05 Lockfile validation]: error: WARNING: lifecycle-allowlist.json: "number" has '
        "empty or non-string justification\n"
        "check[05 Lockfile validation]: error: lifecycle-allowlist.json validation failed with "
        "2 error(s)\n"
    )


def test_step_05_skips_a_scope_that_names_no_lockfile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A scoped run outside this step's files reads nothing and says so."""
    context = make_context(tmp_path, number=5, has_args=True)

    code = lockfile_validation.run(context, ("src/flake.nix",))

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == (
        "check[05 Lockfile validation]: 0 lockfile files in scope — nothing to validate.\n"
    )
    assert captured.err == ""


def test_step_05_reports_a_missing_lockfile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lockfile that is not there is an error naming the path it looked at."""
    _allowlist(tmp_path)
    context = make_context(tmp_path, number=5)

    code = lockfile_validation.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[05 Lockfile validation]: error: lockfile.json not found at "
        f"{Path('src/lockfiles/lockfile.json')}\n"
    )

"""Snapshot tests proving completion generation consumes ``CommandSpec`` objects."""

import json
from pathlib import Path

import pytest

from nucleus.core import cli_schema
from nucleus.core.cli import ROOT_OPTIONS, CommandSpec, Option
from nucleus_apply import cli as apply_cli
from nucleus_bootstrap import cli as bootstrap_cli
from nucleus_check.completions import generate
from nucleus_windows import apply as windows_apply

"""Public API of this test module (empty)."""
__all__ = ()

"""Repository root resolved from this mirrored test path."""
_REPO_ROOT = Path(__file__).resolve().parents[4]

"""Committed completion specification path."""
_SPEC = Path("src/nucleus_check/completions/nucleus-cli-spec.json")

"""Profile template path relative to a test root."""
_PROFILE = Path("src/nucleus_utils/shell/profile.ps1.in")

"""The inventory marker lines the generator refreshes inside the profile template."""
_PROFILE_TEMPLATE = f"{generate._INVENTORY_BEGIN}\n{generate._INVENTORY_END}\n"


def test_committed_cli_spec_equals_rendered_command_specs() -> None:
    """The committed JSON is the byte-stable rendering of the live command specs."""
    committed = (_REPO_ROOT / _SPEC).read_text(encoding="utf-8")
    assert generate.render_spec(_REPO_ROOT) == committed
    assert cli_schema.completion_text(generate.live_specs(_REPO_ROOT)) == committed
    assert committed == committed.replace("\r", "")


def test_migrated_app_entries_match_their_command_specs() -> None:
    """The bootstrap and apply completion entries come from their command specs."""
    document = json.loads((_REPO_ROOT / _SPEC).read_text(encoding="utf-8"))
    apps = {app["name"]: app for app in document["apps"]}
    for specs in (
        (bootstrap_cli.COMMAND_SPEC,),
        (apply_cli.COMMAND_SPEC, windows_apply.COMMAND_SPEC),
    ):
        expected = cli_schema.completion_document(specs)["apps"]
        assert expected == [apps[specs[0].name]]


def test_generation_writes_the_spec_from_command_specs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Generation renders shell, profile, and JSON from one ``CommandSpec`` tree."""
    root = tmp_path / "root"
    profile = root / _PROFILE
    profile.parent.mkdir(parents=True)
    profile.write_text(_PROFILE_TEMPLATE, encoding="utf-8")
    spec = CommandSpec(
        name="demo",
        summary="Demo command.",
        description="Demo command.",
        options=(
            Option(
                long="--scope",
                short=None,
                dest="scope",
                takes_value=True,
                choices=("user", "system"),
                help="Log root.",
            ),
            Option(
                long="--internal",
                short=None,
                dest="internal",
                takes_value=False,
                help="Internal.",
                hidden=True,
            ),
        ),
    )
    specs = (spec,)
    monkeypatch.setattr(generate, "live_specs", lambda root: specs)
    monkeypatch.setattr(generate, "_root", lambda: root)
    assert generate.main(("generate",)) == 0
    written = (root / _SPEC).read_text(encoding="utf-8")
    assert written == cli_schema.completion_text(specs)
    assert "--internal" not in written
    zsh = (root / "src/nucleus_check/completions/zsh/_nucleus").read_text(
        encoding="utf-8"
    )
    assert "_nucleus_demo() {" in zsh
    assert "--scope" in zsh
    assert "--internal" not in zsh
    refreshed = profile.read_text(encoding="utf-8")
    assert "$nucleusDemoFlags" in refreshed
    assert "--internal" not in refreshed


def test_committed_root_flags_match_the_shared_root_options() -> None:
    """The committed completion spec rootFlags come from the shared declaration."""
    document = json.loads((_REPO_ROOT / _SPEC).read_text(encoding="utf-8"))
    expected = cli_schema.completion_document(())["rootFlags"]
    assert document["rootFlags"] == expected
    assert [flag["long"] for flag in document["rootFlags"]] == [
        option.long for option in ROOT_OPTIONS
    ]

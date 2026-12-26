"""Tests for step 15: each app's auto-start mechanism against its host platform."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core.jsonio import JSON
from nucleus_check.checks import app_registry
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The two kind enums the fixture schema declares, read rather than restated."""
_SCHEMA = {
    "definitions": {
        "autostartKind": {
            "enum": [
                "macos-launchagent",
                "macos-system-extension",
                "manual",
                "nixos-xdg-desktop",
                "windows-run-key",
                "windows-startup-folder",
            ]
        },
        "statusIconKind": {
            "enum": [
                "macos-defaults-key",
                "macos-plist",
                "json-file-key",
                "manual",
            ]
        },
    }
}


@pytest.fixture(autouse=True)
def _plain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn colour off so each assertion reads the line itself."""
    monkeypatch.setenv("NO_COLOR", "1")


def _write(root: Path, name: str, document: JSON) -> None:
    """Write one JSON document under ``root``."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def _registry(root: Path, apps: Mapping[str, JSON]) -> None:
    """Write the schema and the app registry a test exercises."""
    _write(root, "src/nucleus_integrations/apps.schema.json", _SCHEMA)
    _write(root, "src/nucleus_integrations/apps.json", apps)


def _apps(hosts: Mapping[str, JSON]) -> dict[str, JSON]:
    """Return a registry with ``hosts`` under one app."""
    return {"$schema": "./apps.schema.json", "Raycast": {"hosts": hosts}}


def test_step_15_passes_an_app_with_a_launcher_and_an_omitted_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A launcher on macOS and a justified omission elsewhere both pass."""
    _registry(
        tmp_path,
        _apps(
            {
                "MacBook": {
                    "platform": "macOS",
                    "kind": "macos-launchagent",
                    "autostartEnabled": True,
                    "statusIcon": {"kind": "macos-plist"},
                },
                "NixOS": {
                    "type": "omitted",
                    "platform": "NixOS",
                    "justification": "Raycast is macOS-only.",
                },
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert (
        captured.out
        == "check[15 App auto-start registry validation]: app registry validation passed.\n"
    )
    assert captured.err == ""


def test_step_15_rejects_a_kind_on_the_wrong_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Linux-only mechanism on Windows fails, naming both platforms."""
    _registry(
        tmp_path,
        _apps(
            {
                "Windows": {
                    "platform": "Windows",
                    "kind": "nixos-xdg-desktop",
                    "autostartEnabled": True,
                }
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'Windows' kind "
        "'nixos-xdg-desktop' is NixOS-only but the host platform is 'Windows'\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 1 error(s)\n"
    )


def test_step_15_rejects_a_kind_the_schema_does_not_declare(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The enum comes from the schema, so a kind outside it fails here too."""
    _registry(
        tmp_path,
        _apps(
            {
                "MacBook": {
                    "platform": "macOS",
                    "kind": "nonsense",
                    "autostartEnabled": True,
                }
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'MacBook' has invalid "
        "kind 'nonsense'\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 1 error(s)\n"
    )


def test_step_15_rejects_a_toggle_under_the_manual_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing launches under ``manual``, so an auto-start toggle there would lie."""
    _registry(
        tmp_path,
        _apps(
            {
                "MacBook": {
                    "platform": "macOS",
                    "kind": "manual",
                    "autostartEnabled": True,
                    "approvalInstructions": "Install it yourself.",
                }
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'MacBook' kind 'manual' "
        "must not set autostartEnabled\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 1 error(s)\n"
    )


def test_step_15_requires_approval_text_where_no_script_can_converge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A manual kind without the text the report prints is incomplete."""
    _registry(
        tmp_path,
        _apps(
            {
                "MacBook": {
                    "platform": "macOS",
                    "kind": "manual",
                }
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'MacBook' kind 'manual' "
        "requires approvalInstructions\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 1 error(s)\n"
    )


def test_step_15_requires_a_justification_for_an_omitted_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every app declares all three hosts, or says why one is left out."""
    _registry(
        tmp_path,
        _apps({"NixOS": {"type": "omitted", "platform": "NixOS"}}),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'NixOS' is omitted but "
        "missing justification\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 1 error(s)\n"
    )


def test_step_15_checks_a_status_icon_kind_like_an_autostart_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The icon enum and the platform prefix both apply to ``statusIcon.kind``."""
    _registry(
        tmp_path,
        _apps(
            {
                "MacBook": {
                    "platform": "macOS",
                    "kind": "macos-launchagent",
                    "autostartEnabled": True,
                    "statusIcon": {"kind": "nixos-xdg-desktop"},
                }
            }
        ),
    )
    context = make_context(tmp_path, number=15)

    code = app_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'MacBook' has invalid "
        "statusIcon kind 'nixos-xdg-desktop'\n"
        "check[15 App auto-start registry validation]: error: apps.json: 'Raycast' host 'MacBook' statusIcon kind "
        "'nixos-xdg-desktop' is NixOS-only but the host platform is 'macOS'\n"
        "check[15 App auto-start registry validation]: error: app registry validation failed with 2 error(s)\n"
    )

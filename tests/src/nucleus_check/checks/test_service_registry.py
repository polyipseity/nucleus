"""Tests for step 08: the service registry against the hosts and the users."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core.jsonio import JSON
from nucleus_check.checks import service_registry
from tests.src.nucleus_check.checks._steps import make_context

"""Public API of this test module (empty)."""
__all__ = ()

"""The platform registry the fixture declares, one host per platform."""
_PLATFORMS = {
    "hosts": {
        "MacBook": {"platform": "macOS"},
        "NixOS": {"platform": "NixOS"},
        "Windows": {"platform": "Windows"},
    }
}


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


def _registry(root: Path, services: Mapping[str, JSON]) -> None:
    """Write the service registry and the platform registry it is compared against."""
    _write(root, "src/nucleus_svc/services.json", services)
    _write(root, "src/nucleus/config/host-platform-registry.json", _PLATFORMS)


def _launchctl(**extra: JSON) -> dict[str, JSON]:
    """Return a macOS host entry that satisfies every rule, with ``extra`` on top."""
    entry: dict[str, JSON] = {
        "type": "macos-launchctl",
        "platform": "macOS",
        "scope": "system",
        "service": "local.caddy",
    }
    entry.update(extra)
    return entry


def test_step_08_passes_a_registry_the_hosts_and_users_agree_with(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A well-formed registry and a user override naming it both pass."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {"displayName": "Caddy", "hosts": {"MacBook": _launchctl()}},
        },
    )
    _write(tmp_path, "src/users/me/services.json", {"caddy": {"enable": True}})
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert (
        captured.out
        == "check[08 Service registry validation]: services.json validation passed\n"
    )
    assert captured.err == ""


def test_step_08_rejects_an_unknown_service_type(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A type outside the declared set fails, naming the service and the host."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {
                "displayName": "Caddy",
                "hosts": {
                    "Windows": {
                        "type": "not-a-service-type",
                        "platform": "Windows",
                        "scope": "system",
                    }
                },
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[08 Service registry validation]: error: services.json: 'caddy' host 'Windows' has invalid "
        "type 'not-a-service-type'\n"
        "check[08 Service registry validation]: error: services.json: 'caddy' host 'Windows' missing "
        "required fields for type 'not-a-service-type'\n"
        "check[08 Service registry validation]: error: services.json validation failed with 2 error(s)\n"
    )


def test_step_08_requires_the_carrier_name_an_autostart_needs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``windows-user-autostart`` without its carrier name cannot start anything."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "hermes-agent": {
                "displayName": "Hermes Agent",
                "hosts": {
                    "Windows": {
                        "type": "windows-user-autostart",
                        "platform": "Windows",
                        "scope": "user",
                        "justification": "Starts with the graphical session.",
                    }
                },
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[08 Service registry validation]: error: services.json: 'hermes-agent' host 'Windows' "
        "missing required fields for type 'windows-user-autostart'\n"
        "check[08 Service registry validation]: error: services.json validation failed with 1 error(s)\n"
    )


def test_step_08_accepts_an_autostart_with_its_carrier_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``windows-user-autostart`` is a known kind, and ``service`` is all it needs."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "hermes-agent": {
                "displayName": "Hermes Agent",
                "hosts": {
                    "Windows": {
                        "type": "windows-user-autostart",
                        "platform": "Windows",
                        "scope": "user",
                        "service": "Hermes Agent",
                        "justification": "Starts with the graphical session.",
                    }
                },
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 0
    assert (
        captured.out
        == "check[08 Service registry validation]: services.json validation passed\n"
    )
    assert captured.err == ""


def test_step_08_rejects_the_retired_platforms_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host list belongs under ``hosts``, and ``platforms`` is rejected."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {
                "displayName": "Caddy",
                "platforms": {"macOS": "macos-launchctl"},
                "hosts": {"MacBook": _launchctl()},
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[08 Service registry validation]: error: services.json: legacy 'platforms' key found — use "
        "'hosts' with platform ref\n"
        "check[08 Service registry validation]: error: services.json validation failed with 1 error(s)\n"
    )


def test_step_08_requires_a_justification_for_a_user_scoped_host(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user agent exists for a reason the system daemon cannot cover, so it says why."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {
                "displayName": "Caddy",
                "hosts": {"MacBook": _launchctl(scope="user")},
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[08 Service registry validation]: error: services.json: 'caddy' host 'MacBook' is "
        "user-scoped but missing justification\n"
        "check[08 Service registry validation]: error: services.json validation failed with 1 error(s)\n"
    )


def test_step_08_rejects_a_platform_ref_the_registry_disagrees_with(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host's platform ref must be the platform the registry assigns that host."""
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {
                "displayName": "Caddy",
                "hosts": {"MacBook": _launchctl(platform="Windows")},
            },
        },
    )
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert (
        "services.json: host platform ref does not match "
        "host-platform-registry.json" in captured.err
    )


def test_step_08_names_the_user_file_that_references_an_unknown_service(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An override naming a service the registry does not declare is an error.

    ``enable: false`` still names the service, so it is still checked.
    """
    _registry(
        tmp_path,
        {
            "$schema": "./services.schema.json",
            "caddy": {"displayName": "Caddy", "hosts": {"MacBook": _launchctl()}},
        },
    )
    _write(tmp_path, "src/users/me/services.json", {"ghost": {"enable": False}})
    _write(tmp_path, "src/users/default/services.json", {"ghost": {"enable": True}})
    context = make_context(tmp_path, number=8)

    code = service_registry.run(context, ())

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == (
        "check[08 Service registry validation]: error: src/users/me/services.json: user 'me' "
        "references unknown service 'ghost'\n"
        "check[08 Service registry validation]: error: services.json validation failed with 1 error(s)\n"
    )

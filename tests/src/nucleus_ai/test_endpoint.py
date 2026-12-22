"""Tests for ``endpoint``: the two networks, the table, and a missing registry."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_table_lists_both_services(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """Each registered network entry prints its resolved URL."""
    assert invoke(["endpoint"]) == 0
    assert capsys.readouterr().out == (
        "Service    Key        Endpoint\n"
        "----------------------------------------------------------------------\n"
        "ollama     default    http://127.0.0.1:11434\n"
        "litellm    default    http://127.0.0.1:4000\n"
    )


def test_the_json_document_carries_both_networks(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` prints one compact document with the whole network objects."""
    assert invoke(["endpoint", "--json"]) == 0
    output = capsys.readouterr().out
    assert output.count("\n") == 1
    assert json.loads(output) == {
        "ollama": {
            "default": {
                "host": "127.0.0.1",
                "port": 11434,
                "protocol": "http",
                "health": {"path": "/api/version", "expect": {"status": 200}},
            }
        },
        "litellm": {
            "default": {
                "host": "127.0.0.1",
                "port": 4000,
                "protocol": "http",
                "health": {"path": "/health/liveliness", "expect": {"status": 200}},
            }
        },
    }


def test_a_service_without_a_network_is_skipped(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    checkout: Path,
) -> None:
    """A registry that omits ``litellm`` prints only the row it has and null in JSON."""
    registry = checkout / "src/nucleus_svc/services.json"
    registry.write_text(
        json.dumps(
            {
                "ollama": {
                    "network": {
                        "default": {
                            "host": "127.0.0.1",
                            "port": 11434,
                            "protocol": "http",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    assert invoke(["endpoint"]) == 0
    assert capsys.readouterr().out == (
        "Service    Key        Endpoint\n"
        "----------------------------------------------------------------------\n"
        "ollama     default    http://127.0.0.1:11434\n"
    )
    assert invoke(["endpoint", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["litellm"] is None


def test_a_missing_registry_is_an_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    checkout: Path,
) -> None:
    """A checkout without the registry names the path it looked for."""
    (checkout / "src/nucleus_svc/services.json").unlink()
    assert invoke(["endpoint"]) == 1
    expected = (
        f"ai: error: services registry not found at "
        f"{checkout / 'src/nucleus_svc/services.json'}\n"
    )
    assert capsys.readouterr().err == expected

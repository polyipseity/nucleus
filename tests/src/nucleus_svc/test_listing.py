"""Verify counting tests for socket-activated rows in the listing renderer."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_svc import cli

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("svc", arguments, frozenset(), {}))


def _register(repo: Path, key: str, *, host_entry: Mapping[str, object]) -> None:
    """Add one user-scope macOS service to the fixture registry."""
    path = repo / "src" / "nucleus_svc" / "services.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document[key] = {
        "displayName": key.title(),
        "firing": "daemon",
        "hosts": {
            "MacBook": {
                "platform": "macOS",
                "type": "macos-launchctl",
                "launchdDomain": "gui",
                "scope": "user",
                **host_entry,
            }
        },
    }
    path.write_text(json.dumps(document), encoding="utf-8")


def test_an_absent_socket_activated_service_is_not_counted_active(
    macos: None,
    repo: Path,
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An absent socket-activated job reports no exit and is not active."""
    del runner
    _register(
        repo,
        "socket-listener",
        host_entry={"service": "local.socket-listener", "socketActivated": True},
    )
    assert _run("verify", "socket-listener") == 1
    captured = capsys.readouterr()
    assert "verify summary: 1 inactive, 0 active" in captured.out
    assert "socket-listener — inactive" in captured.err

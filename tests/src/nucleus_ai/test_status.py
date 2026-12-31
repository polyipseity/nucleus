"""Tests for ``status``: the client, the server, the counts, and the JSON document."""

from collections.abc import Callable

import pytest

from tests.src.nucleus_ai.stub import FakeOllama

"""Public API of this test module (empty)."""
__all__ = ()

"""The pretty JSON document of an available but silent server."""
SILENT = """{
  "version": 1,
  "host": "MacBook",
  "ollama": {
    "available": true,
    "responding": false
  }
}
"""

"""The pretty JSON document of a server that answers, including the counts."""
ANSWERING = """{
  "version": 1,
  "host": "MacBook",
  "ollama": {
    "available": true,
    "responding": true
  },
  "manifest": {
    "desiredModels": 2,
    "installedModels": 1
  }
}
"""


def test_a_missing_client_is_named(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing binary is distinct from a silent server, and nothing else is claimed."""
    FakeOllama(available=False).install(monkeypatch)
    assert invoke(["status"]) == 0
    assert capsys.readouterr().out == (
        "ai: host: MacBook\nai: ollama: not available, binary not found\n"
    )


def test_a_silent_server_is_named(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An installed client whose server does not answer says so."""
    FakeOllama(responding=False).install(monkeypatch)
    assert invoke(["status"]) == 0
    assert capsys.readouterr().out == (
        "ai: host: MacBook\nai: ollama: available\nai: ollama server: not responding\n"
    )


def test_an_up_to_date_set_says_so(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Equal counts report the catalog as converged."""
    FakeOllama(installed_models=("devstral-small-2:24b", "qwen2.5:1.5b")).install(
        monkeypatch
    )
    assert invoke(["status"]) == 0
    assert capsys.readouterr().out == (
        "ai: host: MacBook\n"
        "ai: ollama: available\n"
        "ai: ollama server: responding\n"
        "ai: desired models for MacBook profile: 2\n"
        "ai: installed models: 2\n"
        "ai: model sync: up to date\n"
    )


def test_a_shortfall_warns(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fewer installed than declared warns with the sync command to run."""
    FakeOllama(installed_models=("qwen2.5:1.5b",)).install(monkeypatch)
    assert invoke(["status"]) == 0
    captured = capsys.readouterr()
    assert captured.out.endswith("ai: installed models: 1\n")
    assert captured.err == (
        "ai: warning: some models not yet installed — run 'nucleus ai sync'\n"
    )


def test_an_excess_warns_about_orphans(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """More installed than declared warns that sync will remove the extras."""
    FakeOllama(
        installed_models=("devstral-small-2:24b", "qwen2.5:1.5b", "orphan:llama")
    ).install(monkeypatch)
    assert invoke(["status"]) == 0
    captured = capsys.readouterr()
    assert captured.err == (
        "ai: warning: orphan models detected — run 'nucleus ai sync' to clean up\n"
    )


def test_the_json_document_of_a_silent_server(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The versioned document carries no counts when the server does not answer."""
    FakeOllama(responding=False).install(monkeypatch)
    assert invoke(["status", "--json"]) == 0
    assert capsys.readouterr().out == SILENT


def test_the_json_document_of_an_answering_server(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The counts join the document once the server lists its models."""
    FakeOllama(installed_models=("qwen2.5:1.5b",)).install(monkeypatch)
    assert invoke(["status", "--json"]) == 0
    assert capsys.readouterr().out == ANSWERING

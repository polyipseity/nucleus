"""Tests for ``config``: the resolved values, the profile counts, and the document."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core import stream
from nucleus_ai import context

"""Public API of this test module (empty)."""
__all__ = ()


def test_the_text_lists_resolved_values_and_counts(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """Every value the other subcommands resolve is printed once."""
    assert invoke(["config"]) == 0
    assert capsys.readouterr().out == (
        "ai: host: MacBook\n"
        "ai: ollama host: 127.0.0.1:11434\n"
        "ai: sync timeout: 60s\n"
        "ai: sync poll: 2s\n"
        "\n"
        "Profile      Model Count\n"
        "----------------------------------------\n"
        "MacBook      2\n"
        "NixOS        1\n"
        "Windows      1\n"
    )


def test_the_override_line_appears_only_when_set(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sync profile override is reported when the environment names one."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_PROFILE", "NixOS")
    assert invoke(["config"]) == 0
    assert "ai: sync profile override: NixOS\n" in capsys.readouterr().out


def test_the_json_document_carries_the_same_values(
    invoke: Callable[[list[str]], int], capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` is the versioned document, pretty-printed with a trailing newline."""
    assert invoke(["config", "--json"]) == 0
    output = capsys.readouterr().out
    assert output.startswith('{\n  "version": 1,\n')
    assert json.loads(output) == {
        "version": 1,
        "host": "MacBook",
        "profiles": [
            {"profile": "MacBook", "count": 2},
            {"profile": "NixOS", "count": 1},
            {"profile": "Windows", "count": 1},
        ],
        "env": {
            "OLLAMA_HOST": "127.0.0.1:11434",
            "AI_SYNC_TIMEOUT": "60",
            "AI_SYNC_POLL": "2",
            "AI_SYNC_PROFILE": "",
        },
    }


def test_the_host_follows_the_platform_when_no_override_is_set(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without ``NUCLEUS_HOST`` each platform names its own registry key."""
    monkeypatch.delenv("NUCLEUS_HOST")
    monkeypatch.setattr(sys, "platform", "win32")
    assert invoke(["config"]) == 0
    assert "ai: host: Windows\n" in capsys.readouterr().out


def test_the_declared_manifest_path_resolves_in_the_checkout() -> None:
    """The one manifest every profile reads is the shipped models file."""
    root = Path(__file__).resolve().parents[3]
    assert (root / context.MODELS_MANIFEST).is_file()


def test_the_declared_manifest_is_a_tracked_file() -> None:
    """A manifest only this checkout has would not reach a fresh clone."""
    root = Path(__file__).resolve().parents[3]
    completed = stream.run(
        (
            "git",
            "-C",
            str(root),
            "ls-files",
            "--error-unmatch",
            "--",
            context.MODELS_MANIFEST,
        ),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=False,
    )

    assert completed.ok, completed.stderr

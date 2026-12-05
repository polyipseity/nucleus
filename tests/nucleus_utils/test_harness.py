"""Behaviour of ``nucleus utils harness``: verb listing, routing, and the timeout guard."""

import io
import shutil
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_utils import harness, main

"""Public API of this test module (empty)."""
__all__ = ()

"""The harness verbs every listing must name."""
_VERBS = (
    "check-deletion",
    "continue-turn",
    "decide-call",
    "merge-models",
    "report-sandbox",
    "request-approval",
    "send-notification",
)

"""The retired top-level aliases the dispatch must reject."""
_LEGACY_ALIASES = (
    "harness-approval",
    "harness-drive",
    "harness-filter",
    "harness-notify",
    "safe-delete-guard",
    "sandbox-context",
)

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _invoke(*args: str) -> int:
    """Run one ``nucleus utils`` invocation in-process."""
    return main(Invocation("utils", args, frozenset(), {}))


def _hook_stub(root: Path, verb: str) -> Path:
    """Write a POSIX implementation stub under the router's script root."""
    path = root / "scripts" / "notify" / "harness" / f"{verb}.sh"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '#!/bin/sh\nprintf "stub:%s\\n" "$*"\nprintf "stub-error\\n" >&2\nexit 3\n',
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def test_a_bare_harness_lists_every_verb_and_exits_0(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare ``harness`` prints the verb list to stdout and succeeds."""
    assert _invoke("harness") == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines()[0].startswith("usage: nucleus utils harness ")
    for verb in _VERBS:
        assert verb in captured.out
    assert captured.err == ""


def test_harness_help_lists_every_verb_and_exits_0(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``harness --help`` is the same listing."""
    assert _invoke("harness", "--help") == 0

    captured = capsys.readouterr()
    for verb in _VERBS:
        assert verb in captured.out
    assert captured.err == ""


def test_an_unknown_verb_fails_and_lists_the_valid_verbs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown verb exits non-zero, names the error, and prints the list to stderr."""
    assert _invoke("harness", "no-such-verb") == 1

    captured = capsys.readouterr()
    assert "unknown harness verb: no-such-verb" in captured.err
    assert "send-notification" in captured.err
    assert "merge-models" in captured.err


def test_hook_verbs_route_to_the_platform_implementation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hook verb runs its script, forwards both streams, and returns its status."""
    if sys.platform == "win32":
        pytest.skip("the routing stub is a POSIX shell script")
    monkeypatch.setattr(harness, "_SCRIPT_ROOT", tmp_path)
    _hook_stub(tmp_path, "send-notification")

    assert _invoke("harness", "send-notification", "pi", "done") == 3

    captured = capsys.readouterr()
    assert captured.out == "stub:pi done\n"
    assert captured.err == "stub-error\n"


def test_an_absent_implementation_reports_an_error_instead_of_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing shipped script is one error line and exit 1, never a traceback."""
    if sys.platform == "win32":
        pytest.skip("the routing stub is a POSIX shell script")
    monkeypatch.setattr(harness, "_SCRIPT_ROOT", tmp_path)

    assert _invoke("harness", "decide-call", "pi") == 1

    assert "cannot run" in capsys.readouterr().err


def test_merge_models_routes_to_the_agent_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``merge-models`` runs the shipped agent script and forwards its status."""
    monkeypatch.setattr(harness, "_SCRIPT_ROOT", tmp_path)
    script = tmp_path / "scripts" / "agents" / "merge-harness-models.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import sys\nprint('merged:' + ' '.join(sys.argv[1:]))\nraise SystemExit(4)\n",
        encoding="utf-8",
    )

    assert _invoke("harness", "merge-models", "--check") == 4

    assert capsys.readouterr().out == "merged:--check\n"


def test_check_deletion_routes_to_the_safe_delete_filter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real filter allows an obviously safe command in hook mode."""
    if shutil.which("bun") is None:
        pytest.skip("bun is not installed")
    monkeypatch.setattr(
        sys, "stdin", io.StringIO('{"tool_input":{"command":"echo hi"}}')
    )

    assert _invoke("harness", "check-deletion", "--hook") == 0

    assert capsys.readouterr().out == ""


def test_a_non_numeric_approval_timeout_becomes_a_typed_error_value() -> None:
    """The PowerShell guard replaces a non-integer timeout with ``-2``."""
    assert harness._normalize_approval(("pi", "bash", "rm x", "later")) == (
        "pi",
        "bash",
        "rm x",
        "-2",
    )
    assert harness._normalize_approval(("pi", "bash", "rm x", "30")) == (
        "pi",
        "bash",
        "rm x",
        "30",
    )
    assert harness._normalize_approval(("pi", "bash", "rm x")) == (
        "pi",
        "bash",
        "rm x",
    )


def test_legacy_top_level_aliases_are_rejected_as_unknown_subcommands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every retired alias exits non-zero and names itself as an unknown subcommand."""
    for alias in _LEGACY_ALIASES:
        capsys.readouterr()
        assert _invoke(alias) == 1
        assert "unknown subcommand" in capsys.readouterr().err


def _substitute(value: JSON, key: str) -> JSON:
    """Replace the LiteLLM master-key placeholder with ``key``, recursively."""
    if isinstance(value, str):
        return value.replace("__NUCLEUS_LITELLM_MASTER_KEY__", key)
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, JSON]", value)
        return {name: _substitute(item, key) for name, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        return [_substitute(item, key) for item in value]
    return value


def test_merge_models_round_trips_an_isolated_home(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real merge seeds, verifies, and then rejects a drifted isolated home."""
    home = tmp_path / "home"
    (home / ".pi" / "agent").mkdir(parents=True)
    key = "sk-test-master-key"
    key_file = tmp_path / "litellm-master-key"
    key_file.write_text(key + "\n", encoding="utf-8")
    common = (
        "--home",
        str(home),
        "--repo-root",
        str(_REPO_ROOT),
        "--harness",
        "pi",
        "--litellm-master-key-file",
        str(key_file),
    )

    assert _invoke("harness", "merge-models", *common) == 0
    capsys.readouterr()

    target = home / ".pi" / "agent" / "models.json"
    document = cast("Mapping[str, JSON]", jsonio.read(target))
    providers = cast("Mapping[str, JSON]", document["providers"])
    payload = jsonio.read(
        _REPO_ROOT / "src" / "users" / "default" / "pi" / "litellm-models.json"
    )
    assert providers["litellm"] == _substitute(payload, key)

    assert _invoke("harness", "merge-models", "--check", *common) == 0
    capsys.readouterr()

    drifted = dict(document)
    drifted_providers = dict(providers)
    litellm = cast("Mapping[str, JSON]", drifted_providers["litellm"])
    stale = dict(litellm)
    stale["api"] = f"stale-api-{time.monotonic_ns()}"
    drifted_providers["litellm"] = stale
    drifted["providers"] = drifted_providers
    jsonio.write_atomic(target, drifted)

    assert _invoke("harness", "merge-models", "--check", *common) != 0
    capsys.readouterr()

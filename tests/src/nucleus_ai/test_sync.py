"""Tests for ``sync``: skip conditions, dry runs, pulls, removals, and digests."""

from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus_ai import cli, sync
from tests.src.nucleus_ai.stub import FakeOllama, write_document

"""Public API of this test module (empty)."""
__all__ = ()

"""The pretty JSON document a skipped sync writes when the client is missing."""
SKIPPED_NOT_FOUND = """{
  "profile": "MacBook",
  "dry_run": false,
  "gc_only": false,
  "status": "skipped",
  "reason": "ollama-not-found",
  "pulled": [],
  "removed": []
}
"""

"""The pretty JSON document a dry-run completion writes."""
DRY_RUN_COMPLETED = """{
  "profile": "MacBook",
  "dry_run": true,
  "gc_only": false,
  "status": "completed",
  "pulled": [
    "devstral-small-2:24b",
    "qwen2.5:1.5b"
  ],
  "removed": []
}
"""


def test_a_missing_client_is_a_skip(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No client means nothing to converge, and the run still succeeds."""
    FakeOllama(available=False).install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "ai: ollama not found; skipping sync\n"
    assert captured.err == ""


def test_the_json_skip_document_names_the_reason(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--json`` replaces the skip line with the versioned document."""
    FakeOllama(available=False).install(monkeypatch)
    assert invoke(["sync", "--json"]) == 0
    assert capsys.readouterr().out == SKIPPED_NOT_FOUND


def test_an_unreachable_server_is_a_skip_after_the_wait(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero timeout reports the wait it skipped and succeeds."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_TIMEOUT", "0")
    FakeOllama(responding=False).install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: ollama server unavailable after waiting 0s; skipping sync\n"
    )


def test_a_cold_server_is_waited_for(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The readiness loop polls until the server answers, then syncs."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_TIMEOUT", "2")
    monkeypatch.setenv("NUCLEUS_AI_SYNC_POLL", "1")
    slept: list[int] = []
    monkeypatch.setattr(sync.time, "sleep", slept.append)
    fake = FakeOllama(
        ready_answers=[False, True],
        installed_models=("devstral-small-2:24b", "qwen2.5:1.5b"),
    )
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: waiting up to 2s for ollama server readiness...\n"
        "ai: sync completed (profile=MacBook)\n"
    )
    assert slept == [1]


def test_dry_run_reports_planned_pulls_and_removals(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--dry-run`` names both planned actions and changes nothing."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b", "orphan:llama"))
    fake.install(monkeypatch)
    assert invoke(["sync", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: [dry-run] would pull devstral-small-2:24b\n"
        "ai: [dry-run] would remove orphan:llama\n"
        "ai: sync completed (profile=MacBook, not actually running due to --dry-run)\n"
    )
    assert fake.pulls == []
    assert fake.removals == []


def test_gc_only_skips_every_pull(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--gc-only`` removes orphans and leaves the manifest models alone."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b", "orphan:llama"))
    fake.install(monkeypatch)
    assert invoke(["sync", "--gc-only", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: [dry-run] would remove orphan:llama\n"
        "ai: sync completed (profile=MacBook, not actually running due to "
        "--dry-run, gc-only mode (no pulls))\n"
    )
    assert fake.pulls == []


def test_no_gc_only_cancels_gc_only(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The later flag wins, so pulls are planned again."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",))
    fake.install(monkeypatch)
    assert invoke(["sync", "--gc-only", "--no-gc-only", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: [dry-run] would pull devstral-small-2:24b\n"
        "ai: sync completed (profile=MacBook, not actually running due to --dry-run)\n"
    )


def test_a_pull_is_verified_against_the_lockfile(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    checkout: Path,
) -> None:
    """A matching digest is reported after the pull lands."""
    write_document(
        checkout,
        "src/lockfiles/lockfile.json",
        {
            "version": 1,
            "ollama": {
                "MacBook": [
                    {"name": "devstral-small-2", "tag": "24b", "digest": "sha256:a"}
                ]
            },
        },
    )
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",), digest="sha256:a")
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: pulling devstral-small-2:24b\n"
        "ai: digest verified for devstral-small-2:24b\n"
        "ai: sync completed (profile=MacBook)\n"
    )
    assert fake.pulls == ["devstral-small-2:24b"]


def test_a_digest_mismatch_is_a_warning(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    checkout: Path,
) -> None:
    """A digest that differs from the lockfile warns and still completes."""
    write_document(
        checkout,
        "src/lockfiles/lockfile.json",
        {
            "version": 1,
            "ollama": {
                "MacBook": [
                    {"name": "devstral-small-2", "tag": "24b", "digest": "sha256:a"}
                ]
            },
        },
    )
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",), digest="sha256:b")
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out.endswith("ai: sync completed (profile=MacBook)\n")
    assert captured.err == (
        "ai: warning: digest mismatch for devstral-small-2:24b "
        "(expected sha256:a, got sha256:b)\n"
    )


def test_a_pull_that_never_appears_in_the_list_fails(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pull the client does not then list is an error, not a success."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",), pull_installs=False)
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "ai: pulling devstral-small-2:24b\n"
    assert captured.err == (
        "ai: error: devstral-small-2:24b was pulled but is not in 'ollama list'\n"
    )


def test_a_failed_pull_propagates_its_status(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The client's non-zero status becomes the command's status."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",), pull_status=7)
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 7
    captured = capsys.readouterr()
    assert captured.err == (
        "ai: error: ollama pull devstral-small-2:24b exited with status 7\n"
    )


def test_a_failed_removal_propagates_its_status(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A removal the client refuses fails the run."""
    fake = FakeOllama(
        installed_models=("devstral-small-2:24b", "qwen2.5:1.5b", "orphan:llama"),
        remove_status=3,
    )
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 3
    captured = capsys.readouterr()
    assert captured.err == "ai: error: ollama rm orphan:llama exited with status 3\n"


def test_the_profile_flag_overrides_the_host(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--ollama-profile`` selects another manifest profile."""
    fake = FakeOllama(installed_models=())
    fake.install(monkeypatch)
    assert invoke(["sync", "--ollama-profile", "NixOS", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "ai: [dry-run] would pull qwen2.5:1.5b\n"
        "ai: sync completed (profile=NixOS, not actually running due to --dry-run)\n"
    )


def test_the_ai_profile_alias_selects_the_same_profile(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--ai-profile`` is the documented alias."""
    fake = FakeOllama(installed_models=())
    fake.install(monkeypatch)
    assert invoke(["sync", "--ai-profile", "Windows", "--dry-run"]) == 0
    assert "profile=Windows" in capsys.readouterr().out


def test_the_environment_selects_the_profile(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``NUCLEUS_AI_SYNC_PROFILE`` wins over the host and loses to the flag."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_PROFILE", "Windows")
    fake = FakeOllama(installed_models=())
    fake.install(monkeypatch)
    assert invoke(["sync", "--dry-run"]) == 0
    assert "profile=Windows" in capsys.readouterr().out


def test_the_completed_json_document_lists_what_would_change(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--json`` replaces every planning line with the document."""
    fake = FakeOllama(installed_models=())
    fake.install(monkeypatch)
    assert invoke(["sync", "--dry-run", "--json"]) == 0
    assert capsys.readouterr().out == DRY_RUN_COMPLETED


def test_an_unknown_argument_prints_the_usage(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The subcommand refuses a flag it does not own, then prints the usage."""
    FakeOllama().install(monkeypatch)
    assert invoke(["sync", "--bogus"]) == 1
    captured = capsys.readouterr()
    assert captured.err == (
        f"ai: error: sync: unsupported argument '--bogus'\n{cli._USAGE}"
    )


def test_a_profile_flag_without_a_value_is_an_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A value flag at the end of the arguments reports the missing value."""
    FakeOllama().install(monkeypatch)
    assert invoke(["sync", "--ollama-profile"]) == 1
    assert capsys.readouterr().err == "ai: error: --ollama-profile requires a value\n"


def test_an_undeclared_profile_is_an_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    checkout: Path,
) -> None:
    """A profile the manifest does not declare fails before any pull."""
    fake = FakeOllama()
    fake.install(monkeypatch)
    assert invoke(["sync", "--ollama-profile", "Bogus"]) == 1
    assert fake.pulls == []
    expected = (
        f"ai: error: profile 'Bogus' is not declared in "
        f"{checkout / 'src/nucleus_ai/configs/ollama/models.json'}\n"
    )
    assert capsys.readouterr().err == expected

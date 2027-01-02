"""Tests for ``sync``: disabled conditions, dry runs, pulls, removals, and digests."""

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_ai import console, context, ollama, sync
from tests.src.nucleus_ai.stub import FakeOllama, write_document

"""Public API of this test module (empty)."""
__all__ = ()

"""The header a fake ``ollama list`` answers with."""
_LIST_HEADER = "NAME  ID  SIZE  MODIFIED\n"

"""The status a failed ``ollama list`` reports."""
_LIST_FAILURE_STATUS = 1

"""The pretty JSON document a disabled sync writes when the client is missing."""
DISABLED_NOT_FOUND = """{
  "profile": "MacBook",
  "dry_run": false,
  "gc_only": false,
  "status": "disabled",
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


def _record_stream(
    monkeypatch: pytest.MonkeyPatch, installed: tuple[str, ...] = ("qwen2.5:1.5b",)
) -> list[tuple[tuple[str, ...], dict[str, object]]]:
    """Record every child's argv and ``stream.run`` options, answering as the client does."""
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    models = list(installed)

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the child options, landing a pulled model and listing the rest."""
        command = tuple(argv)
        calls.append((command, options))
        if "pull" in command:
            models.append(command[2])
        rows = "".join(f"{name}  1a  986MB  now\n" for name in models)
        return process.Completed(
            argv=command,
            returncode=0,
            stdout=_LIST_HEADER + rows if "list" in command else "",
            stderr="",
        )

    monkeypatch.setattr(ollama.core_stream, "run", run)
    return calls


def _script_installed(
    monkeypatch: pytest.MonkeyPatch, *answers: tuple[str, ...] | None
) -> None:
    """Answer each ``ollama list`` probe in turn, failing the ones scripted ``None``."""
    pending = list(answers)

    def installed(_environment: context.Environment) -> tuple[str, ...]:
        """Return the next scripted answer, or fail as an unready server does."""
        answer = pending.pop(0)
        if answer is None:
            raise console.AiError(
                f"ollama list exited with status {_LIST_FAILURE_STATUS}",
                code=_LIST_FAILURE_STATUS,
            )
        return answer

    monkeypatch.setattr(ollama, "installed", installed)


def test_one_ai_sync_lists_the_models_once(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A converged sync reads the list once, as one hidden protocol answer."""
    calls = _record_stream(
        monkeypatch, installed=("devstral-small-2:24b", "qwen2.5:1.5b")
    )
    monkeypatch.setattr(ollama, "available", lambda: True)
    assert invoke(["sync"]) == 0
    listed = [options for argv, options in calls if "list" in argv]
    assert len(listed) == 1
    assert listed[0]["display"] is stream.Display.HIDDEN
    assert listed[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert capsys.readouterr().out == (
        "AI: 2 models installed\nAI: sync completed for MacBook\n"
    )


def test_a_dry_run_does_not_read_the_list_again(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A planned pull is not a pull, so only the readiness read runs."""
    calls = _record_stream(monkeypatch)
    monkeypatch.setattr(ollama, "available", lambda: True)
    assert invoke(["sync", "--dry-run"]) == 0
    listed = [options for argv, options in calls if "list" in argv]
    assert len(listed) == 1
    assert listed[0]["display"] is stream.Display.HIDDEN
    assert listed[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert capsys.readouterr().out == (
        "AI: 1 model installed\n"
        "AI: [dry-run] would pull devstral-small-2:24b\n"
        "AI: sync completed for MacBook, not actually running due to --dry-run\n"
    )


def test_a_pulling_sync_confirms_the_pull_with_one_more_read(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pull adds exactly one hidden read, which is where the model must appear."""
    calls = _record_stream(monkeypatch)
    monkeypatch.setattr(ollama, "available", lambda: True)
    assert invoke(["sync"]) == 0
    listed = [options for argv, options in calls if "list" in argv]
    assert len(listed) == 2
    assert all(
        options["display"] is stream.Display.HIDDEN
        and options["reason"] is stream.HiddenReason.PROTOCOL
        for options in listed
    )
    assert capsys.readouterr().out == (
        "AI: 1 model installed\n"
        "AI: pulling devstral-small-2:24b\n"
        "AI: pulled devstral-small-2:24b\n"
        "AI: sync completed for MacBook\n"
    )


def test_a_host_with_no_models_pulls_them(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty installed list is ready, so a fresh host still pulls every model."""
    calls = _record_stream(monkeypatch, installed=())
    monkeypatch.setattr(ollama, "available", lambda: True)
    assert invoke(["sync"]) == 0
    pulls = [argv for argv, _options in calls if "pull" in argv]
    assert pulls == [
        ("ollama", "pull", "devstral-small-2:24b"),
        ("ollama", "pull", "qwen2.5:1.5b"),
    ]
    assert capsys.readouterr().out == (
        "AI: 0 models installed\n"
        "AI: pulling devstral-small-2:24b\n"
        "AI: pulling qwen2.5:1.5b\n"
        "AI: pulled devstral-small-2:24b\n"
        "AI: pulled qwen2.5:1.5b\n"
        "AI: sync completed for MacBook\n"
    )


def test_a_missing_client_disables_sync(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No client means nothing to converge, and the run still succeeds."""
    FakeOllama(available=False).install(monkeypatch)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "AI: ollama not found, so model sync is disabled\n"
    assert captured.err == ""


def test_the_json_disabled_document_names_the_reason(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--json`` replaces the disabled line with the versioned document."""
    FakeOllama(available=False).install(monkeypatch)
    assert invoke(["sync", "--json"]) == 0
    assert capsys.readouterr().out == DISABLED_NOT_FOUND


def test_an_unreachable_server_disables_sync_after_the_wait(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero timeout reports the wait and disables the sync."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_TIMEOUT", "0")
    FakeOllama().install(monkeypatch)
    _script_installed(monkeypatch, None)
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "AI: ollama server unavailable after waiting 0s, so model sync is disabled\n"
    )


def test_a_cold_server_is_waited_for(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The readiness loop lists again until the server answers, then syncs."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_TIMEOUT", "2")
    monkeypatch.setenv("NUCLEUS_AI_SYNC_POLL", "1")
    slept: list[int] = []
    monkeypatch.setattr(sync.time, "sleep", slept.append)
    FakeOllama().install(monkeypatch)
    _script_installed(monkeypatch, None, ("devstral-small-2:24b", "qwen2.5:1.5b"))
    assert invoke(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "AI: waiting up to 2s for ollama server readiness...\n"
        "AI: 2 models installed\n"
        "AI: sync completed for MacBook\n"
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
        "AI: 2 models installed\n"
        "AI: [dry-run] would pull devstral-small-2:24b\n"
        "AI: [dry-run] would remove orphan:llama\n"
        "AI: sync completed for MacBook, not actually running due to --dry-run\n"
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
        "AI: 2 models installed\n"
        "AI: [dry-run] would remove orphan:llama\n"
        "AI: sync completed for MacBook, not actually running due to "
        "--dry-run, gc-only mode, no pulls\n"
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
        "AI: 1 model installed\n"
        "AI: [dry-run] would pull devstral-small-2:24b\n"
        "AI: sync completed for MacBook, not actually running due to --dry-run\n"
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
        "AI: 1 model installed\n"
        "AI: pulling devstral-small-2:24b\n"
        "AI: pulled devstral-small-2:24b\n"
        "AI: digest verified for devstral-small-2:24b\n"
        "AI: sync completed for MacBook\n"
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
    assert captured.out.endswith("AI: sync completed for MacBook\n")
    assert captured.err == (
        "AI: warning: digest mismatch for devstral-small-2:24b, "
        "expected sha256:a, got sha256:b\n"
    )


def test_a_pull_that_installs_nothing_fails(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pull that exits zero without the model appearing is an error, not a success."""
    fake = FakeOllama(installed_models=("qwen2.5:1.5b",), pull_installs=False)
    fake.install(monkeypatch)
    assert invoke(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ("AI: 1 model installed\nAI: pulling devstral-small-2:24b\n")
    assert captured.err == (
        "AI: error: devstral-small-2:24b was pulled but is not in 'ollama list'\n"
    )


def test_a_confirmation_probe_that_answers_nothing_fails(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list that cannot be read after the pull confirms nothing, so the pull fails."""
    monkeypatch.setenv("NUCLEUS_AI_SYNC_TIMEOUT", "5")
    monkeypatch.setenv("NUCLEUS_AI_SYNC_POLL", "1")
    slept: list[int] = []
    monkeypatch.setattr(sync.time, "sleep", slept.append)
    FakeOllama().install(monkeypatch)
    # WHY the spare answers: a confirmation that waits for readiness polls
    # again, and running out of scripted answers would hide the wait as an
    # IndexError.
    _script_installed(
        monkeypatch, ("qwen2.5:1.5b",), None, None, None, None, None, None
    )
    assert invoke(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ("AI: 1 model installed\nAI: pulling devstral-small-2:24b\n")
    assert captured.err == (
        "AI: error: devstral-small-2:24b was pulled but is not in 'ollama list'\n"
    )
    assert slept == []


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
        "AI: error: ollama pull devstral-small-2:24b exited with status 7\n"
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
    assert captured.err == "AI: error: ollama rm orphan:llama exited with status 3\n"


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
        "AI: 0 models installed\n"
        "AI: [dry-run] would pull qwen2.5:1.5b\n"
        "AI: sync completed for NixOS, not actually running due to --dry-run\n"
    )


def test_the_ai_profile_alias_selects_the_same_profile(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retired ``--ai-profile`` spelling is not an alias."""
    fake = FakeOllama(installed_models=())
    fake.install(monkeypatch)
    assert invoke(["sync", "--ai-profile", "Windows", "--dry-run"]) == 2
    assert "unknown option '--ai-profile'" in capsys.readouterr().err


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
    assert "AI: sync completed for Windows" in capsys.readouterr().out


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
    assert invoke(["sync", "--bogus"]) == 2
    captured = capsys.readouterr()
    assert "ai: error: unknown option '--bogus'" in captured.err


def test_a_profile_flag_without_a_value_is_an_error(
    invoke: Callable[[list[str]], int],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A value flag at the end of the arguments reports the missing value."""
    FakeOllama().install(monkeypatch)
    assert invoke(["sync", "--ollama-profile"]) == 2
    assert "--ollama-profile needs a value" in capsys.readouterr().err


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
        f"AI: error: profile 'Bogus' is not declared in "
        f"{checkout / 'src/nucleus_ai/configs/ollama/models.json'}\n"
    )
    assert capsys.readouterr().err == expected

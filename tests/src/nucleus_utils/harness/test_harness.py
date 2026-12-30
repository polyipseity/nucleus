"""Behaviour of ``nucleus utils harness``: verb listing, routing, and the timeout guard."""

import os
import shlex
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus import Invocation
from nucleus.core import jsonio, repo
from nucleus.core.jsonio import JSON
from nucleus_utils import harness, main
from nucleus_utils.harness import decide_call, request_approval
from tests.src.nucleus_utils.support import point_home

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

"""Top-level names that are not harness verbs and must be rejected."""
_UNKNOWN_TOP_LEVEL_NAMES = (
    "harness-approval",
    "harness-drive",
    "harness-filter",
    "harness-notify",
    "safe-delete-guard",
    "sandbox-context",
)

"""The repository root of this checkout."""
_REPO_ROOT = Path(__file__).resolve().parents[4]

"""The host key every provisioning test merges for."""
_HOST = "MacBook"

"""The registry the provisioning tests merge: one harness with a dotted slot."""
_PROVISION_REGISTRY = jsonio.dumps(
    {
        "harnesses": [
            {
                "harness": "pi",
                "path": "~/.pi/models.json",
                "format": "json",
                "slot": {"kind": "dotted-key", "path": "providers.litellm"},
                "payload": "src/users/default/pi/litellm-models.json",
            }
        ]
    }
)


def _invoke(*args: str) -> int:
    """Run one ``nucleus utils`` invocation in-process."""
    return main(Invocation("utils", args, frozenset(), {}))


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


def test_repeatable_harness_option_marks_its_help_placeholder(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The repeatable ``--harness`` option shows its kind in help."""
    assert _invoke("harness", "merge-models", "--help") == 0
    out = capsys.readouterr().out
    assert "--harness" in out
    assert "<HARNESS>..." in out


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
    assert _invoke("harness", "no-such-verb") == 2

    captured = capsys.readouterr()
    assert "unknown command 'no-such-verb'" in captured.err
    assert "usage: nucleus utils harness" in captured.err


def test_decide_call_runs_in_process_and_renders_the_harness_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The router answers the verb itself, in the vocabulary the harness parses.

    No platform script is consulted any more, so the answer arrives as one
    document on stdout whatever the host.
    """
    point_home(monkeypatch, tmp_path)
    monkeypatch.setattr(decide_call, "decide", lambda *_a, **_k: _verdict())
    monkeypatch.setattr(decide_call.shutil, "which", lambda _name: "/usr/bin/bun")
    monkeypatch.setattr(
        harness, "_read_payload", lambda: '{"command": "ls", "tool_name": "bash"}'
    )

    assert _invoke("harness", "decide-call", "cursor") == 0
    assert jsonio.loads(capsys.readouterr().out) == {"permission": "allow"}


def _verdict() -> object:
    """Return an allowing verdict, so the runner never reaches the approval gate."""
    return decide_call._Verdict(
        "allow", "safe-delete (allow): read-only", "safe-delete", "allow"
    )


def test_send_notification_runs_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The verb runs in-process, so no script under the script root is consulted."""
    point_home(monkeypatch, tmp_path)

    assert _invoke("harness", "send-notification", "pi", "done", "--json") == 0

    document = cast("Mapping[str, JSON]", jsonio.loads(capsys.readouterr().out))
    assert document["harness"] == "pi"
    assert document["event"] == "done"
    # WHY dropped, not disabled: nothing is configured under this home, so the
    # default channels are enabled and none of them can reach a transport.
    assert document["status"] == "dropped"


def test_merge_models_runs_in_process(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``merge-models`` calls the merge module directly and forwards its status."""
    seen: list[tuple[str, ...]] = []

    def fake_merge(**options: object) -> int:
        """Record the forwarded options and answer a failure status."""
        seen.append(tuple(sorted(options)))
        return 4

    monkeypatch.setattr(harness.merge_harness_models, "merge_options", fake_merge)

    assert _invoke("harness", "merge-models", "--check") == 4

    assert seen == [
        (
            "check",
            "harness",
            "home",
            "host",
            "litellm_master_key_file",
            "registry",
            "repo_root",
        )
    ]
    assert capsys.readouterr() == ("", "")


def test_check_deletion_forwards_the_shipped_filter_and_its_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The router runs the shipped filter with the caller's argv and returns its status."""
    if sys.platform == "win32":
        pytest.skip("the bun stub is a POSIX shell script")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    argv_log = tmp_path / "bun.argv"
    bun = bin_dir / "bun"
    bun.write_text(
        "#!/bin/sh\n"
        f'for _arg in "$@"; do printf \'%s\\n\' "$_arg" >>{shlex.quote(str(argv_log))}; done\n'
        'printf "filter-output\\n"\n'
        "exit 5\n",
        encoding="utf-8",
    )
    bun.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    assert _invoke("harness", "check-deletion", "--hook") == 5

    filter_script = (
        _REPO_ROOT / "src" / "nucleus_utils" / "harness" / "filters" / "safe-delete.ts"
    )
    assert argv_log.read_text(encoding="utf-8").splitlines() == [
        str(filter_script),
        "--hook",
    ]
    assert capsys.readouterr().out == "filter-output\n"


def test_the_shipped_filter_is_reachable_from_the_package() -> None:
    """The filter lives inside the bundled ``nucleus_utils`` package.

    The store app links ``$out/src`` to the script tree, which copies the Python
    packages into it, so the filter module resolves from its own package in the
    checkout and the bundle alike.
    """
    assert harness._FILTER == (
        _REPO_ROOT / "src" / "nucleus_utils" / "harness" / "filters" / "safe-delete.ts"
    )
    assert harness._FILTER.is_file()


def test_a_non_numeric_approval_timeout_is_a_typed_resolver_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The resolver answers an invalid wait with a deny, never a parse failure.

    The resolver reads the wait value directly and types the outcome itself, so a
    non-integer becomes a deny with a reason rather than a parse error.
    """
    point_home(monkeypatch, tmp_path)

    assert _invoke("harness", "request-approval", "pi", "bash", "rm x", "later") == 0

    document = cast("Mapping[str, JSON]", jsonio.loads(capsys.readouterr().out))
    assert document["decision"] == "deny"
    assert document["source"] == "resolver-error"
    assert "whole number of seconds" in cast("str", document["reason"])


def test_request_approval_answers_ask_when_no_terminal_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hook under a GUI editor has no terminal, and silence is not a refusal."""
    point_home(monkeypatch, tmp_path)
    state = tmp_path / ".local" / "state" / "nucleus"
    state.mkdir(parents=True)
    (state / "config.json").write_text(
        '{"harness-approval": {"sources": ["prompt"]}}', encoding="utf-8"
    )
    monkeypatch.setattr(
        request_approval._Terminal, "open", classmethod(lambda _cls: None)
    )

    assert _invoke("harness", "request-approval", "pi", "bash", "rm x") == 0

    document = cast("Mapping[str, JSON]", jsonio.loads(capsys.readouterr().out))
    assert document["decision"] == "ask"
    assert document["source"] == "none"


def test_unknown_top_level_names_are_rejected_as_unknown_subcommands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every unknown top-level name exits non-zero and names itself as an unknown subcommand."""
    for alias in _UNKNOWN_TOP_LEVEL_NAMES:
        capsys.readouterr()
        assert _invoke(alias) == 2
        assert "unknown command" in capsys.readouterr().err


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


def _checkout(root: Path, *, marker: str) -> Path:
    """Return a checkout-shaped tree whose pi payload carries ``marker``."""
    configs = root / "src" / "nucleus_utils" / "configs"
    payload = root / "src" / "users" / "default" / "pi" / "litellm-models.json"
    configs.mkdir(parents=True)
    payload.parent.mkdir(parents=True)
    (configs / "harness-models.json").write_text(_PROVISION_REGISTRY, encoding="utf-8")
    payload.write_text(jsonio.dumps({"marker": marker}), encoding="utf-8")
    return root


def test_model_payloads_come_from_the_live_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store-snapshot argument still reads every payload from the live checkout."""
    live = _checkout(tmp_path / "repo", marker="live")
    snapshot = _checkout(tmp_path / "store" / "source", marker="snapshot")
    home = tmp_path / "home"
    monkeypatch.setattr(repo, "repository_root", lambda: live)
    # WHY the env pin: resolving a non-store hint publishes it, so the pin keeps
    # that write from outliving the test.
    monkeypatch.setenv("NUCLEUS_REPO_ROOT", str(live))

    assert _invoke("harness", "provision-models", str(snapshot), _HOST, str(home)) == 0

    document = cast("Mapping[str, JSON]", jsonio.read(home / ".pi" / "models.json"))
    assert document["providers"] == {"litellm": {"marker": "live"}}


def test_an_unresolvable_checkout_is_one_error_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that cannot be resolved fails as this step's own single line."""
    cause = "cannot determine the nucleus repository root"

    def unresolved() -> Path:
        """Refuse to name a checkout, as the repo owner does when none is found."""
        raise repo.RepositoryError(cause)

    monkeypatch.setattr(repo, "repository_root", unresolved)

    assert (
        _invoke(
            "harness",
            "provision-models",
            "/nix/store/x-source",
            _HOST,
            str(tmp_path / "home"),
        )
        == 1
    )

    captured = capsys.readouterr()
    assert cause in captured.err
    assert len(captured.err.splitlines()) == 1

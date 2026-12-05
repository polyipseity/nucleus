"""The default action: the age guard, the pinned bump, and the SOPS rewrap."""

import json
import time
from pathlib import Path

import pytest

from nucleus_update import console, context, flake, usage
from tests.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def test_help_prints_the_usage(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The update help is the top-level usage text."""
    assert flake.run(repo, ["--help"]) == 0
    assert "update options:" in capsys.readouterr().out


def test_unknown_argument_reports_and_repeats_usage(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown flag fails with the usage on stderr, as the shell did."""
    assert flake.run(repo, ["--nope"]) == 1
    captured = capsys.readouterr()
    assert "unsupported argument '--nope'" in captured.err
    assert "update options:" in captured.err


def test_disabled_stages_only_close_the_run(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-flake --no-sops`` touches nothing and prints the done line."""
    assert flake.run(repo, ["--no-flake", "--no-sops"]) == 0
    assert capsys.readouterr().out.strip() == "update: done"


def test_guard_refuses_a_young_pin(
    repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin inside the 14-day window stops the run before any query."""
    lock = repo / "src" / "flake.lock"
    lock.write_text(
        json.dumps(
            {"nodes": {"nixpkgs_4": {"locked": {"lastModified": int(time.time())}}}}
        )
    )
    assert flake.run(repo, []) == 1
    captured = capsys.readouterr()
    assert "nixpkgs guard: pinned commit is 0d old, minimum is 14d" in captured.err
    assert "Use --force to bypass." in captured.err
    assert runner.calls == []


def test_force_skips_the_guard(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--force`` reaches the bump even when the pin is fresh."""
    lock = repo / "src" / "flake.lock"
    lock.write_text(
        json.dumps(
            {"nodes": {"nixpkgs": {"locked": {"lastModified": int(time.time())}}}}
        )
    )
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    assert flake.run(repo, ["--force"]) == 0
    assert runner.called(
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "flake",
        "lock",
        "--override-input",
        "nixpkgs",
        "github:NixOS/nixpkgs/abc123",
        "--flake",
        str(repo / "src"),
    )
    assert "pinning nixpkgs to abc123" in capsys.readouterr().out


def test_nix_child_gets_the_merged_configuration(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NIX_CONFIG`` disables automatic GC and ``NIX_PATH`` names the pin."""
    monkeypatch.setenv("NIX_CONFIG", "extra-setting = true")
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    assert flake.run(repo, ["--no-sops"]) == 0
    environment = runner.environments[0]
    assert environment is not None
    assert environment["NIX_CONFIG"].endswith("min-free = 0")
    assert environment["NIX_CONFIG"].startswith("extra-setting = true")
    assert environment["NIX_PATH"] == "nixpkgs=/nix/store/pinned-nixpkgs"


def test_transient_fetch_failure_is_named(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rate limit gets its own message instead of a generic failure."""
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    runner.answer(
        "nix",
        "--option",
        "warn-dirty",
        "false",
        "flake",
        "lock",
        "--override-input",
        "nixpkgs",
        "github:NixOS/nixpkgs/abc123",
        "--flake",
        str(repo / "src"),
        stderr="error: API rate limit exceeded\n",
        returncode=1,
    )
    assert flake.run(repo, ["--no-sops"]) == 1
    captured = capsys.readouterr()
    assert "API rate limit exceeded" in captured.err
    assert "flake update failed due to transient fetch/rate-limit error" in captured.err
    assert "done" not in captured.out


def test_latest_eligible_queries_the_cutoff(
    repo: Path, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The GitHub query carries the exact UTC cutoff and yields the first sha."""
    monkeypatch.setattr(context, "now", lambda: 1_700_000_000)
    url = (
        "https://api.github.com/repos/NixOS/nixpkgs/commits"
        "?sha=nixos-unstable&until=2023-10-31T22:13:20Z&per_page=1"
    )
    runner.answer("curl", "-s", url, stdout=json.dumps([{"sha": "deadbeef"}]))
    assert flake._latest_eligible(repo) == "deadbeef"


def test_latest_eligible_reports_an_empty_response(
    repo: Path,
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An empty or unparsable answer is a reported failure, not a pin."""
    monkeypatch.setattr(context, "now", lambda: 1_700_000_000)
    assert flake._latest_eligible(repo) is None
    assert "could not determine eligible nixpkgs commit" in capsys.readouterr().err


def test_first_revision_rejects_every_non_commit_shape() -> None:
    """Only a non-empty ``sha`` on the first element is a revision."""
    assert flake._first_revision('[{"sha": "abc"}]') == "abc"
    assert flake._first_revision("[]") is None
    assert flake._first_revision("{}") is None
    assert flake._first_revision("not json") is None
    assert flake._first_revision('[{"sha": ""}]') is None


def test_sops_rewraps_secrets_and_wallpapers(
    repo: Path, runner: Runner, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Every encrypted asset is rewrapped in place, secrets before wallpapers."""
    (repo / ".sops.yaml").write_text("creation_rules: []\n")
    secrets = repo / "src" / "secrets" / "users" / "default.yml"
    secrets.parent.mkdir(parents=True)
    secrets.write_text("secret\n")
    wallpaper = (
        repo / "src" / "users" / "default" / "wallpapers" / "encrypted" / "w.sops"
    )
    wallpaper.parent.mkdir(parents=True)
    wallpaper.write_text("encrypted\n")
    assert flake.run(repo, ["--no-flake"]) == 0
    calls = [call for call in runner.calls if call[0] == "sops"]
    assert calls == [
        (
            "sops",
            "--config",
            str(repo / ".sops.yaml"),
            "updatekeys",
            "--yes",
            str(secrets),
        ),
        (
            "sops",
            "--config",
            str(repo / ".sops.yaml"),
            "updatekeys",
            "--yes",
            str(wallpaper),
        ),
    ]
    assert capsys.readouterr().out.strip() == "update: done"


def test_sops_failure_keeps_the_child_status(
    repo: Path, runner: Runner, commands: set[str]
) -> None:
    """The stage passes sops's exit status through without inventing a message."""
    secret = repo / "src" / "secrets" / "users" / "default.yml"
    secret.parent.mkdir(parents=True)
    secret.write_text("secret\n")
    runner.answer(
        "sops",
        "--config",
        str(repo / ".sops.yaml"),
        "updatekeys",
        "--yes",
        str(secret),
        returncode=7,
    )
    with pytest.raises(console.UpdateError) as raised:
        flake.run(repo, ["--no-flake"])
    assert raised.value.code == 7
    assert raised.value.reported


def test_usage_writer_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``write_update(stderr=True)`` is what the error paths use."""
    usage.write_update(stderr=True)
    assert "lockfile  Query each available tool" in capsys.readouterr().err

"""The default action: the age guard, the pinned bump, and the SOPS rewrap."""

import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import process, stream
from nucleus_update import cli, console, context, flake
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()

"""The lockfile every guard reads, relative to the checkout."""
_LOCK = Path("src") / "flake.lock"


def _parse(arguments: list[str]) -> core_cli.Parsed:
    """Parse one update default-action invocation."""
    return core_cli.parse_invocation(
        cli.COMMAND_SPEC,
        Invocation("update", tuple(arguments), frozenset(), {}),
    )


"""The program file a probe and a spawn name for sops on this host.

WHY: a Windows tool file is ``sops.exe``, and the message that names a missing
one, the probe, and every recorded argv must agree with the spawn.
"""
_SOPS = process.executable("sops")


def _lock(*, revision: str = "old", modified: int = 0) -> str:
    """Return a flake lock whose root ``nixpkgs`` input pins ``revision``."""
    return json.dumps(
        {
            "nodes": {
                "nixpkgs_4": {"locked": {"lastModified": modified, "rev": revision}},
                "root": {"inputs": {"nixpkgs": "nixpkgs_4"}},
            },
            "root": "root",
            "version": 7,
        }
    )


def _write_output_lock(argv: tuple[str, ...], *, revision: str) -> None:
    """Write the lock a working ``nix`` child would have produced."""
    index = argv.index("--output-lock-file")
    Path(argv[index + 1]).write_text(_lock(revision=revision))


def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The update help comes from the shared renderer."""
    usage = core_cli.render_help(cli.COMMAND_SPEC)
    assert "-h, --help" in usage


def test_unknown_argument_reports_and_repeats_usage() -> None:
    """An unknown flag is refused by the shared parser."""
    with pytest.raises(core_cli.UsageError, match="unknown option '--nope'"):
        _parse(["--nope"])


def test_disabled_stages_only_close_the_run(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-flake --no-sops`` touches nothing and prints the done line."""
    assert flake.run(repo, _parse(["--no-flake", "--no-sops"])) == 0
    assert capsys.readouterr().out.strip() == "update: done"


def test_guard_refuses_a_young_pin(
    repo: Path, runner: Runner, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pin inside the 14-day window stops the run before any query."""
    lock = repo / "src" / "flake.lock"
    lock.write_text(_lock(revision="old", modified=int(time.time())))
    assert flake.run(repo, _parse([])) == 1
    captured = capsys.readouterr()
    assert "nixpkgs guard: pinned commit is 0d old, minimum is 14d" in captured.err
    assert "Use --force to bypass." in captured.err
    assert runner.calls == []


def test_unreadable_lock_stops_the_guard(repo: Path, runner: Runner) -> None:
    """An unreadable lock fails, naming the file, instead of reading as epoch."""
    (repo / "src" / "flake.lock").mkdir()
    with pytest.raises(console.UpdateError) as raised:
        flake.run(repo, _parse([]))
    assert "cannot read" in str(raised.value)
    assert str(repo / _LOCK) in str(raised.value)
    assert raised.value.code == 1
    assert runner.calls == []


def test_malformed_lock_stops_the_guard(repo: Path, runner: Runner) -> None:
    """A corrupt lock fails, naming the file and the parse error."""
    (repo / "src" / "flake.lock").write_text('{"nodes":')
    with pytest.raises(console.UpdateError) as raised:
        flake.run(repo, _parse([]))
    assert "invalid JSON" in str(raised.value)
    assert str(repo / _LOCK) in str(raised.value)
    assert raised.value.code == 1
    assert runner.calls == []


def test_lock_without_a_timestamp_stops_the_guard(repo: Path, runner: Runner) -> None:
    """A lock whose nixpkgs node lost ``lastModified`` cannot be gated."""
    (repo / "src" / "flake.lock").write_text(
        json.dumps(
            {
                "nodes": {
                    "nixpkgs": {"locked": {"rev": "old"}},
                    "root": {"inputs": {"nixpkgs": "nixpkgs"}},
                }
            }
        )
    )
    with pytest.raises(console.UpdateError) as raised:
        flake.run(repo, _parse([]))
    assert "lastModified" in str(raised.value)
    assert str(repo / _LOCK) in str(raised.value)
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
    lock.write_text(_lock(revision="old", modified=int(time.time())))
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    runner.hook = lambda argv: _write_output_lock(argv, revision="abc123")
    assert flake.run(repo, _parse(["--force"])) == 0
    call = runner.calls[0]
    assert call[:2] == ("nix", "--option")
    assert call[4:7] == ("flake", "lock", "--override-input")
    assert call[7] == "nixpkgs"
    assert call[8] == "github:NixOS/nixpkgs/abc123"
    assert call[9] == "--output-lock-file"
    assert call[11] == str(repo / "src")
    captured = capsys.readouterr()
    assert "pinning nixpkgs to abc123" in captured.out
    assert "nixpkgs old -> abc123" in captured.out
    assert "update: done" in captured.out
    assert json.loads(lock.read_text())["nodes"]["nixpkgs_4"]["locked"]["rev"] == (
        "abc123"
    )


def test_child_that_writes_no_lock_fails(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An exit 0 without a produced lock is a failure, never a done line."""
    (repo / "src" / "flake.lock").write_text(_lock(modified=0))
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    assert flake.run(repo, _parse(["--no-sops"])) == 1
    captured = capsys.readouterr()
    assert "nix flake lock exited 0 but wrote no lock file" in captured.err
    assert "done" not in captured.out


def test_child_that_keeps_the_old_pin_fails(
    repo: Path,
    runner: Runner,
    commands: set[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A produced lock still on the old pin leaves the checked-in lock alone."""
    lock = repo / "src" / "flake.lock"
    lock.write_text(_lock(revision="old", modified=0))
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    runner.hook = lambda argv: _write_output_lock(argv, revision="old")
    assert flake.run(repo, _parse(["--no-sops"])) == 1
    captured = capsys.readouterr()
    assert "pinned nixpkgs to old, not abc123" in captured.err
    assert "done" not in captured.out
    assert json.loads(lock.read_text())["nodes"]["nixpkgs_4"]["locked"]["rev"] == (
        "old"
    )


def test_nix_child_gets_the_merged_configuration(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NIX_CONFIG`` disables automatic GC and ``NIX_PATH`` names the pin."""
    (repo / "src" / "flake.lock").write_text(_lock(modified=0))
    monkeypatch.setenv("NIX_CONFIG", "extra-setting = true")
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")
    runner.hook = lambda argv: _write_output_lock(argv, revision="abc123")
    assert flake.run(repo, _parse(["--no-sops"])) == 0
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
    (repo / "src" / "flake.lock").write_text(_lock(modified=0))
    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setattr(flake, "_latest_eligible", lambda root: "abc123")

    def fail(argv: tuple[str, ...]) -> None:
        """Answer this exact child with the transient GitHub failure."""
        runner.answer(*argv, stderr="error: API rate limit exceeded\n", returncode=1)

    runner.hook = fail
    assert flake.run(repo, _parse(["--no-sops"])) == 1
    captured = capsys.readouterr()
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
    assert flake.run(repo, _parse(["--no-flake"])) == 0
    calls = [call for call in runner.calls if call[0] == _SOPS]
    assert calls == [
        (
            _SOPS,
            "--config",
            str(repo / ".sops.yaml"),
            "updatekeys",
            "--yes",
            str(secrets),
        ),
        (
            _SOPS,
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
        _SOPS,
        "--config",
        str(repo / ".sops.yaml"),
        "updatekeys",
        "--yes",
        str(secret),
        returncode=7,
    )
    with pytest.raises(console.UpdateError) as raised:
        flake.run(repo, _parse(["--no-flake"]))
    assert raised.value.code == 7
    assert raised.value.reported


def test_sops_names_the_windows_program(
    repo: Path, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Windows host probes and spawns ``sops.exe``, never the bare name."""
    secret = repo / "src" / "secrets" / "users" / "default.yml"
    secret.parent.mkdir(parents=True)
    secret.write_text("secret\n")
    probed: list[str] = []

    def which(name: str) -> str:
        """Record the probed program name and resolve it."""
        probed.append(name)
        return f"/stub/{name}"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(context.shutil, "which", which)
    assert flake.run(repo, _parse(["--no-flake"])) == 0
    assert probed == ["sops.exe"]
    assert runner.calls == [
        (
            "sops.exe",
            "--config",
            str(repo / ".sops.yaml"),
            "updatekeys",
            "--yes",
            str(secret),
        )
    ]


def test_missing_sops_stops_before_any_rewrap(
    repo: Path, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rewrap fails by name when sops is absent, and ``--no-sops`` skips it."""
    secret = repo / "src" / "secrets" / "users" / "default.yml"
    secret.parent.mkdir(parents=True)
    secret.write_text("secret\n")
    monkeypatch.setattr(context.shutil, "which", lambda name: None)
    with pytest.raises(console.UpdateError, match=re.escape(f"{_SOPS} is required")):
        flake.run(repo, _parse(["--no-flake"]))
    assert runner.calls == []
    assert flake.run(repo, _parse(["--no-flake", "--no-sops"])) == 0


def test_shared_help_lists_every_option(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shared help lists the declared update options."""
    assert "--force" in core_cli.render_help(cli.COMMAND_SPEC)


def test_update_build_forwards_before_exit(
    tmp_path: Path,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The flake lock build forwards both streams before the child exits."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        'print("build-marker", flush=True)\n'
        f"pathlib.Path({str(ready)!r}).touch()\n"
        f"while not pathlib.Path({str(gate)!r}).exists():\n"
        "    time.sleep(0.02)\n"
        'print("build-error", file=sys.stderr, flush=True)\n'
        "raise SystemExit(0)\n"
    )
    observed: list[tuple[tuple[str, ...], dict[str, object]]] = []
    real_run = stream.run

    def fake_run(command, **options):
        """Record the updater options and run a real child through the stream."""
        observed.append((tuple(command), dict(options)))
        return real_run(
            (sys.executable, "-c", script),
            display=options["display"],
            label=options["label"],
            shown_argv=tuple(command),
            env=options.get("env"),
            check=False,
        )

    monkeypatch.setenv("NUCLEUS_FLAKE_INPUTS_NIXPKGS", "/nix/store/pinned-nixpkgs")
    monkeypatch.setenv("NUCLEUS_TEST_SECRET", "must-not-appear")
    monkeypatch.setattr(flake.stream, "run", fake_run)
    result: list[process.Completed] = []

    def build() -> None:
        """Run the real nix lock update and record its completed child."""
        result.append(flake._run_nix(("flake", "lock"), repo))

    thread = threading.Thread(target=build)
    thread.start()
    output = ""
    error = ""
    deadline = time.monotonic() + 5
    try:
        while time.monotonic() < deadline:
            captured = capsys.readouterr()
            output += captured.out
            error += captured.err
            if ready.exists() and "build-marker" in output:
                break
            time.sleep(0.02)
        assert thread.is_alive()
        assert ready.exists()
        assert "build-marker" in output
        assert "update: running nix" in error
        gate.write_text("release", encoding="utf-8")
    finally:
        if thread.is_alive():
            gate.write_text("release", encoding="utf-8")
        thread.join(timeout=5)
    captured = capsys.readouterr()
    output += captured.out
    error += captured.err
    assert not thread.is_alive()
    assert len(result) == 1
    assert result[0].ok
    assert "update: build-marker" in output
    assert "update: build-error" in error
    assert observed
    assert all(options["display"] is stream.Display.LIVE for _, options in observed)
    assert all(options["label"] == "update" for _, options in observed)
    assert "must-not-appear" not in output
    assert "must-not-appear" not in error

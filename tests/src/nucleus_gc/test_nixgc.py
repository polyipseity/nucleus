"""Tests for the Nix store children: collection, generation expiry, deduplication."""

import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.platform_ import Host
from nucleus_gc import caches, console, context, nixgc, steps
from tests.src.nucleus_gc.stub import only

"""Public API of this test module (empty)."""
__all__ = ()

"""The unpatched stream runner, used by stream-double tests."""
_REAL_RUN = stream.run

"""A test of the bounded Nix collection, which only a POSIX host can run.

WHY: the double is a ``#!/bin/sh`` script, the child leads its own process group,
and the deadline stops it with a group signal. Windows has none of the three, and
it has no Nix store to collect, so the supervision it would exercise cannot exist
there.
"""
_nix_gc = pytest.mark.skipif(
    sys.platform == "win32",
    reason="nix-collect-garbage and the process-group supervision are POSIX-only",
)


def _completed(argv: tuple[str, ...], status: int = 0) -> process.Completed:
    """Return a finished child with the given argv and status."""
    return process.Completed(argv=argv, returncode=status, stdout="", stderr="")


def _stub(directory: Path, name: str, body: str) -> Path:
    """Write an executable shell stub named ``name`` and return its path."""
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def test_the_filesystem_probe_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``findmnt`` answer decides deduplication, so it never prints."""
    seen: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with one filesystem type."""
        seen.append(dict(options))
        return process.Completed(
            argv=tuple(argv), returncode=0, stdout="btrfs\n", stderr=""
        )

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc._filesystem(Path("/nix/store")) == "btrfs"
    assert seen[0]["display"] is stream.Display.HIDDEN
    assert seen[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in seen[0]
    assert "err" not in seen[0]


def test_collect_garbage_configures_a_labeled_merged_live_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The GC child streams merged output live under ``gc`` with the lock watch."""
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the configured stream call without spawning a child."""
        seen.append((tuple(argv), options))
        return _completed(tuple(argv))

    monkeypatch.setenv("NUCLEUS_NIX_COLLECT_GARBAGE_BIN", "fake-collector")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "30")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 0
    assert seen[0][0] == ("fake-collector", "--delete-older-than", "7d")
    options = seen[0][1]
    assert options["display"] is stream.Display.LIVE
    assert options["label"] == "GC"
    assert options["merge"] is True
    assert options["check"] is False
    watch = options["watch"]
    assert isinstance(watch, stream.LockWatch)
    assert watch.start_marker == "waiting for the big garbage collector lock"
    assert watch.end_marker == "finding garbage collector roots"
    assert watch.deadline == 30
    assert watch.interval == 1


def test_collect_garbage_sets_min_free_zero_and_keeps_other_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The explicit collector child sets min-free = 0 and keeps the caller's settings."""
    captured: list[object] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the child environment and answer success."""
        captured.append(options["env"])
        return _completed(tuple(argv))

    monkeypatch.setenv(
        "NIX_CONFIG",
        "sandbox = false\nmin-free = 16000000000\nexperimental-features = flakes",
    )
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 0
    env = captured[0]
    assert isinstance(env, dict)
    config = env["NIX_CONFIG"]
    assert isinstance(config, str)
    lines = config.splitlines()
    assert "min-free = 0" in lines
    assert "min-free = 16000000000" not in lines
    assert "sandbox = false" in lines
    assert any(
        line.startswith("experimental-features = ") and "flakes" in line
        for line in lines
    )


def test_collect_garbage_config_replaces_min_free_and_keeps_settings() -> None:
    """The collector config replacement keeps every other inherited setting."""
    config = nixgc.collect_garbage_config(
        "sandbox = false\nmin-free = 16000000000\nexperimental-features = flakes"
    )
    assert config.splitlines() == [
        "sandbox = false",
        "min-free = 0",
        "experimental-features = flakes dynamic-derivations nix-command",
    ]


def test_collect_garbage_exits_with_the_child_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing collection is reported to the caller, not swallowed."""
    seen: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the resolved argv and fail without spawning a child."""
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == "GC"
        seen.append(tuple(argv))
        return _completed(tuple(argv), 3)

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 3
    assert seen == [("nix-collect-garbage", "--delete-older-than", "7d")]


def test_gc_reports_elapsed_wait_zero_and_each_interval(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The wait callback formats elapsed zero and every later interval."""

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Invoke the configured wait callback at zero and one second."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        watch.on_wait(0)
        watch.on_wait(1)
        return _completed(tuple(argv))

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "30")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 0
    out = capsys.readouterr().out
    assert (
        "GC: waiting for the Nix garbage collector lock, "
        "elapsed 0s, deadline 30s" in out
    )
    assert (
        "GC: waiting for the Nix garbage collector lock, "
        "elapsed 1s, deadline 30s" in out
    )


def test_gc_expiry_reports_the_bounded_wait_and_returns_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An expiry callback warns with the wait detail and ends collection with 1."""

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Hand the configured watch an expiry without spawning a child."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        argv_tuple = tuple(argv)
        watch.on_expire(
            stream.WaitExpired(
                argv=argv_tuple, waited=1, deadline=1, last_output_age=0.5
            )
        )
        return _completed(argv_tuple)

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "30")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 1
    err = capsys.readouterr().err
    assert (
        "timed out waiting for the Nix store lock after 1s, "
        "deadline 1s, last output 0s ago" in err
    )


def test_gc_does_not_expire_without_the_lock_marker(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child that never prints the marker returns its own status, not expiry."""

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Return a failing child without invoking the wait callbacks."""
        return _completed(tuple(argv), 4)

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 4
    assert "timed out waiting for the Nix store lock" not in capsys.readouterr().err


def test_collect_garbage_zero_deadline_waits_for_the_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero deadline disables the bound and keeps the watch at zero."""
    seen: list[stream.LockWatch] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Capture the zero-deadline watch and finish successfully."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        seen.append(watch)
        return _completed(tuple(argv))

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "0")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 0
    assert seen[0].deadline == 0


def test_collect_garbage_reassembles_split_cross_stream_markers(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Merged output joins a marker split across chunks and stream ends the wait."""
    script = (
        "import sys, time\n"
        "sys.stdout.write('waiting for the big '); sys.stdout.flush()\n"
        "time.sleep(0.05)\n"
        "sys.stderr.write('garbage collector lock\\n'); sys.stderr.flush()\n"
        "time.sleep(0.05)\n"
        "sys.stdout.write('finding garbage '); sys.stdout.flush()\n"
        "time.sleep(0.05)\n"
        "sys.stderr.write('collector roots\\n'); sys.stderr.flush()\n"
        "time.sleep(1.3)\n"
    )

    def run(
        argv: tuple[str, ...],
        *,
        display: stream.Display,
        label: str,
        reason: stream.HiddenReason | None,
        cwd: Path | None,
        env: Mapping[str, str] | None,
        merge: bool,
        watch: stream.LockWatch | None,
        check: bool,
    ) -> process.Completed:
        """Run the chunked child through the real stream with the GC options."""
        del argv
        marker_child = (sys.executable, "-u", "-c", script)
        return _REAL_RUN(
            marker_child,
            display=display,
            label=label,
            reason=reason,
            cwd=cwd,
            env=env,
            merge=merge,
            watch=watch,
            check=check,
        )

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 0
    captured = capsys.readouterr()
    assert "waiting for the Nix garbage collector lock" in captured.out
    assert "timed out waiting for the Nix store lock" not in captured.err


@_nix_gc
def test_collect_garbage_honours_the_binary_seam(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``NUCLEUS_NIX_COLLECT_GARBAGE_BIN`` replaces the resolved binary."""
    recorded = tmp_path / "argv.txt"
    stub = _stub(tmp_path, "collector", f'printf "%s\\n" "$@" > {recorded}')
    monkeypatch.setenv("NUCLEUS_NIX_COLLECT_GARBAGE_BIN", str(stub))
    assert nixgc.collect_garbage("14d") == 0
    assert recorded.read_text().splitlines() == ["--delete-older-than", "14d"]


def test_expire_generations_reports_a_missing_profile_as_a_no_op(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile that does not exist is a no-op, not an error."""
    profile = tmp_path / "home-manager"
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    out = capsys.readouterr().out
    assert out == (
        f"GC: profile '{profile}' is not present, generation expiry is a no-op\n"
    )
    assert "skipping" not in out


def test_expire_generations_reports_nix_env_unavailable_as_a_no_op(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without ``nix-env`` reports a no-op instead of failing."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: None)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    out = capsys.readouterr().out
    assert (
        f"GC: nix-env unavailable, generation expiry for '{profile}' is a no-op" in out
    )
    assert "skipping" not in out


@pytest.mark.parametrize(
    ("sudo_prefix", "hint"),
    (((), ""), (("sudo", "-n"), " (via sudo)")),
)
def test_expire_generations_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    sudo_prefix: tuple[str, ...],
    hint: str,
) -> None:
    """A dry run names the intersection and the escalation, and calls nothing."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        nixgc.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert (
        nixgc.expire_generations(
            profile, "7", "7d", dry_run=True, sudo_prefix=sudo_prefix
        )
        == 0
    )
    assert calls == []
    assert capsys.readouterr().out == (
        f"GC: [dry-run] would expire generations on '{profile}', "
        f"keep newest 7 AND newer than 7d{hint}\n"
    )


def test_expire_generations_runs_the_two_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The intersection is age first, then the newest-count call."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        calls.append(tuple(argv))
        return _completed(tuple(argv))

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    assert calls == [
        ("/bin/nix-env", "-p", str(profile), "--delete-generations", "7d"),
        ("/bin/nix-env", "-p", str(profile), "--delete-generations", "+7"),
    ]


def test_expire_generations_escalates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """System generations on macOS run ``nix-env`` through sudo."""
    profile = tmp_path / "system"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        nixgc.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert (
        nixgc.expire_generations(
            profile, "7", "7d", dry_run=False, sudo_prefix=("sudo", "-n")
        )
        == 0
    )
    assert calls[0][:5] == ("sudo", "-n", "-H", "/bin/nix-env", "-p")


def test_expire_generations_switches_to_the_target_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A root scheduler runs Home Manager expiry as the recorded user."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    monkeypatch.setenv("NIX_CONFIG", "min-free = 0")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        nixgc.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert (
        nixgc.expire_generations(
            profile,
            "7",
            "7d",
            dry_run=False,
            sudo_prefix=("sudo", "-n"),
            as_user="admin",
        )
        == 0
    )
    assert calls[0][:9] == (
        "sudo",
        "-n",
        "-u",
        "admin",
        "-H",
        "env",
        "NIX_CONFIG=min-free = 0",
        "NUCLEUS_NONINTERACTIVE=1",
        "/bin/nix-env",
    )


def test_expire_generations_stops_at_the_first_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failing age call returns its status without the count call."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        calls.append(tuple(argv))
        return _completed(tuple(argv), 4)

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 4
    assert len(calls) == 1


def test_expire_generations_prints_its_introduction_line_and_one_label(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The introduction and both children carry the one generations label."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    labels: list[object] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the label of each nix-env child and answer success."""
        labels.append(options["label"])
        return _completed(tuple(argv))

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    out = capsys.readouterr().out
    assert out == (
        f"generations: expiring generations on '{profile}', "
        "keep newest 7 and newer than 7d\n"
    )
    assert labels == ["generations", "generations"]


def test_generation_expiry_failure_fails_its_step_and_later_steps_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed generation expiry records its step and lets later steps run."""
    profile = tmp_path / "system"
    profile.write_text("")
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (profile,))
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    labels: list[object] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the child label and answer with a failed expiry status."""
        labels.append(options["label"])
        return _completed(tuple(argv), 4)

    monkeypatch.setattr(nixgc.stream, "run", run)
    later: list[str] = []
    monkeypatch.setattr(
        nixgc, "collect_garbage", lambda expiry: later.append(expiry) or 0
    )
    failed = steps.run_steps(tmp_path, only(system_gc=True, nix_gc=True))
    assert [identity.name for identity in failed] == ["system generations"]
    assert later == ["7d"]
    assert labels == ["system generations"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert (
        f"system generations: expiring generations on '{profile}', "
        "keep newest 7 and newer than 7d" in lines
    )
    assert "✗ system generations nix-env exited 4" in lines
    assert captured.err.splitlines()[-1] == (
        "GC: error: failed steps: system generations"
    )


def test_home_generation_target_resolution_failure_fails_its_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Home Manager target that cannot resolve fails its step, not the run."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")

    def fail(_username: str) -> Path:
        """Refuse the target home lookup like an unresolvable account."""
        raise console.GcError("cannot resolve the home directory of 'admin'")

    monkeypatch.setattr(context, "target_home", fail)
    monkeypatch.setattr(steps, "_dispatch_user", lambda *_args: 0)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    later: list[str] = []
    monkeypatch.setattr(caches, "journald", lambda expiry: later.append(expiry) or 0)
    failed = steps.run_steps(tmp_path, only(hm_gc=True, journald_gc=True))
    assert [identity.name for identity in failed] == ["home generations"]
    assert later == ["7d"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert (
        "home generations: error: cannot resolve the home directory of 'admin'"
        in captured.err.splitlines()
    )
    assert "✗ home generations generation expiry failed 1" in lines
    assert any(line.startswith("✓ journald done in ") for line in lines)
    assert captured.err.splitlines()[-1] == (
        "GC: error: failed steps: home generations"
    )


def _btrfs_host(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    filesystem: str = "btrfs",
    binary: str | None = "/bin/duperemove",
) -> Path:
    """Bind a Linux host with a store under ``tmp_path`` and return its hashfile."""
    store = tmp_path / "store"
    store.mkdir()
    hashfile = tmp_path / "duperemove" / "hashfile"
    monkeypatch.setattr(nixgc, "current_host", lambda: Host.LINUX)
    monkeypatch.setattr(nixgc, "_STORE", store)
    monkeypatch.setattr(nixgc, "_HASHFILE", hashfile)
    monkeypatch.setattr(nixgc, "_filesystem", lambda _path: filesystem)
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: binary)
    return hashfile


def test_duperemove_skips_every_host_it_cannot_deduplicate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-Linux host is not applicable rather than a failure."""
    monkeypatch.setattr(nixgc, "current_host", lambda: Host.MACOS)
    assert nixgc.duperemove(dry_run=False) == 0
    assert capsys.readouterr().out == ""


def test_duperemove_skips_a_store_that_is_not_btrfs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store on any other filesystem has nothing to deduplicate."""
    _btrfs_host(monkeypatch, tmp_path, filesystem="ext4")
    assert nixgc.duperemove(dry_run=False) == 0
    assert capsys.readouterr().out == ""


def test_duperemove_skips_a_store_it_cannot_inspect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An undeterminable filesystem is not applicable, not a failure."""
    _btrfs_host(monkeypatch, tmp_path, filesystem="")
    assert nixgc.duperemove(dry_run=False) == 0
    assert capsys.readouterr().out == ""


def test_duperemove_skips_a_host_without_a_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No store means no deduplication, whatever the filesystem would be."""
    _btrfs_host(monkeypatch, tmp_path)
    monkeypatch.setattr(nixgc, "_STORE", tmp_path / "absent")
    assert nixgc.duperemove(dry_run=False) == 0
    assert capsys.readouterr().out == ""


def test_a_btrfs_store_without_the_binary_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The weekly pass is expected to deduplicate, so a missing binary fails it."""
    _btrfs_host(monkeypatch, tmp_path, binary=None)
    assert nixgc.duperemove(dry_run=False) == 1
    assert "not executable at duperemove" in capsys.readouterr().err


@pytest.mark.parametrize(("dry_run", "runs"), ((True, False), (False, True)))
def test_duperemove_dry_run_reports_instead_of_running(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
    runs: bool,
) -> None:
    """A dry run names the exact command and spawns nothing."""
    hashfile = _btrfs_host(monkeypatch, tmp_path)
    store = tmp_path / "store"
    recorded: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the child and record its argv."""
        recorded.append(argv)
        return _completed(tuple(argv))

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.duperemove(dry_run=dry_run) == 0
    out = capsys.readouterr().out
    if runs:
        assert recorded == [
            ("/bin/duperemove", "-dr", f"--hashfile={hashfile}", str(store))
        ]
        assert hashfile.parent.is_dir()
        assert out == f"duperemove: deduplicating {store}\n"
        assert "running" not in out
    else:
        assert recorded == []
        assert out == (
            "duperemove: [dry-run] would run duperemove -dr "
            f"--hashfile={hashfile} {store}\n"
        )


@pytest.mark.parametrize(
    ("raw", "seconds", "interval"),
    (
        (None, 600, 30),
        ("45", 45, 45),
        ("0", 0, 30),
        ("-5", -5, 30),
        ("", 600, 30),
        ("abc", 600, 30),
        ("1-2", 600, 30),
    ),
)
def test_deadline_and_interval_parsing(
    raw: str | None, seconds: int, interval: int
) -> None:
    """A non-number falls back to the default instead of failing the run."""
    assert nixgc._whole_seconds(raw, 600) == seconds
    assert nixgc._interval(raw) == interval


def test_gc_malformed_env_values_keep_the_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed deadline and interval fall back to the scheduled GC defaults."""
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "soon")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "banana")
    watched: list[stream.LockWatch] = []

    def fake_run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Capture the watch and finish the child without spawning anything."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        watched.append(watch)
        return _completed(tuple(argv))

    monkeypatch.setattr(nixgc.stream, "run", fake_run)
    assert nixgc.collect_garbage("7d") == 0
    assert watched[0].deadline == 600
    assert watched[0].interval == 30


def test_gc_negative_deadline_disables_the_bound(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A negative deadline clamps to zero instead of failing the watch."""
    seen: list[stream.LockWatch] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Capture the clamped watch and return a failing child status."""
        watch = options["watch"]
        assert isinstance(watch, stream.LockWatch)
        seen.append(watch)
        return _completed(tuple(argv), 4)

    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "-5")
    monkeypatch.setattr(nixgc.stream, "run", run)
    assert nixgc.collect_garbage("7d") == 4
    assert seen[0].deadline == 0
    assert "timed out waiting for the Nix store lock" not in capsys.readouterr().err


def test_missing_collect_garbage_binary_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing binary surfaces as the child's own failure status."""
    missing = tmp_path / "absent"
    monkeypatch.setenv("NUCLEUS_NIX_COLLECT_GARBAGE_BIN", str(missing))
    with pytest.raises(FileNotFoundError):
        nixgc.collect_garbage("7d")


def test_console_error_line_does_not_raise() -> None:
    """``error_line`` writes the line without unwinding, unlike ``error``."""
    console.error_line("failed step")
    with pytest.raises(console.GcError):
        console.error("fatal")

"""Tests for the Nix store children: collection, generation expiry, deduplication."""

import os
import sys
import time
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.platform_ import Host
from nucleus_gc import console, nixgc

"""Public API of this test module (empty)."""
__all__ = ()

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


@_nix_gc
def test_collect_garbage_passes_output_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The child's merged output reaches stdout under the gc label."""
    stub = _stub(
        tmp_path,
        "nix-collect-garbage",
        'echo "waiting for the big garbage collector lock"\n'
        'echo "finding garbage collector roots"\n'
        'echo "123 store paths deleted"\n',
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    assert nixgc.collect_garbage("7d") == 0
    assert stub.exists()
    out = capsys.readouterr().out.splitlines()
    assert [
        line
        for line in out
        if not line.startswith("gc: waiting for the Nix garbage collector lock")
    ] == [
        "gc: waiting for the big garbage collector lock",
        "gc: finding garbage collector roots",
        "gc: 123 store paths deleted",
    ]


@_nix_gc
def test_collect_garbage_exits_with_the_child_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failing collection is reported to the caller, not swallowed."""
    _stub(tmp_path, "nix-collect-garbage", "exit 3")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert nixgc.collect_garbage("7d") == 3


@_nix_gc
def test_gc_prints_immediate_wait_notice_and_repeats_at_interval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lock wait reports elapsed zero at the marker and repeats each interval."""
    stub = _stub(
        tmp_path,
        "nix-collect-garbage",
        'echo "waiting for the big garbage collector lock"\nsleep 1.6',
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "30")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    assert nixgc.collect_garbage("7d") == 0
    assert stub.exists()
    out = capsys.readouterr().out
    assert (
        "gc: waiting for the Nix garbage collector lock "
        "(elapsed 0s, deadline 30s)" in out
    )
    assert (
        "gc: waiting for the Nix garbage collector lock "
        "(elapsed 1s, deadline 30s)" in out
    )


@_nix_gc
def test_gc_expires_only_after_lock_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A marker followed by silence expires the wait and stops the child."""
    pid_file = tmp_path / "pid"
    _stub(
        tmp_path,
        "nix-collect-garbage",
        f"echo $$ > {pid_file}\n"
        'echo "waiting for the big garbage collector lock"\nsleep 30',
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "30")
    started = time.monotonic()
    assert nixgc.collect_garbage("7d") == 1
    assert time.monotonic() - started < 10
    err = capsys.readouterr().err
    assert (
        "timed out waiting for the Nix store lock after 1s "
        "(deadline 1s, last output " in err
    )
    child = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)


@_nix_gc
def test_gc_does_not_expire_without_the_lock_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A child that never prints the marker runs past the deadline to its own status."""
    _stub(tmp_path, "nix-collect-garbage", "sleep 1.3\nexit 4")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    assert nixgc.collect_garbage("7d") == 4
    assert "timed out waiting for the Nix store lock" not in capsys.readouterr().err


@_nix_gc
def test_gc_end_marker_ends_the_wait_without_expiry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The roots marker ends the lock wait, so a long sleep does not expire."""
    _stub(
        tmp_path,
        "nix-collect-garbage",
        'echo "waiting for the big garbage collector lock"\n'
        'echo "finding garbage collector roots"\nsleep 1.5',
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "1")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    assert nixgc.collect_garbage("7d") == 0
    captured = capsys.readouterr()
    assert "finding garbage collector roots" in captured.out
    assert "timed out waiting for the Nix store lock" not in captured.err


@_nix_gc
def test_collect_garbage_zero_deadline_waits_for_the_child(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A zero deadline disables the bound, so the child runs to completion."""
    _stub(tmp_path, "nix-collect-garbage", "sleep 1")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "0")
    started = time.monotonic()
    assert nixgc.collect_garbage("7d") == 0
    assert time.monotonic() - started >= 0.9


@_nix_gc
def test_collect_garbage_reassembles_a_split_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A line the child writes in two pieces arrives whole on stdout."""
    _stub(
        tmp_path,
        "nix-collect-garbage",
        "printf 'waiting for the big garbage'\nsleep 1\nprintf ' collector lock...\\n'",
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert nixgc.collect_garbage("7d") == 0
    assert "waiting for the big garbage collector lock" in capsys.readouterr().out


@_nix_gc
def test_collect_garbage_stops_progress_after_finding_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The heartbeat stops once the child reports finding the collector roots."""
    _stub(
        tmp_path,
        "nix-collect-garbage",
        'echo "waiting for the big garbage collector lock"\n'
        'echo "finding garbage collector roots"\nsleep 1.5',
    )
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL", "1")
    assert nixgc.collect_garbage("7d") == 0
    out = capsys.readouterr().out
    assert "gc: waiting for the Nix garbage collector lock (elapsed 0s" in out
    assert "(elapsed 1s" not in out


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


def test_expire_generations_skips_a_missing_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile that does not exist is a skip, not an error."""
    profile = tmp_path / "home-manager"
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    assert capsys.readouterr().out == (
        f"gc: profile '{profile}' not found; skipping generation expiry\n"
    )


def test_expire_generations_skips_without_nix_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A host without ``nix-env`` says so instead of failing."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: None)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 0
    assert "nix-env unavailable" in capsys.readouterr().out


@pytest.mark.parametrize(("sudo", "hint"), ((False, ""), (True, " (via sudo)")))
def test_expire_generations_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    sudo: bool,
    hint: str,
) -> None:
    """A dry run names the intersection and the escalation, and calls nothing."""
    profile = tmp_path / "home-manager"
    profile.write_text("")
    monkeypatch.setattr(nixgc.shutil, "which", lambda _name: "/bin/nix-env")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        nixgc.process,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=True, sudo=sudo) == 0
    assert calls == []
    assert capsys.readouterr().out == (
        f"gc: [dry-run] would expire generations on '{profile}' "
        f"(keep newest 7 AND newer than 7d){hint}\n"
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

    monkeypatch.setattr(nixgc.process, "run", run)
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
        nixgc.process,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False, sudo=True) == 0
    assert calls[0][:4] == ("sudo", "-H", "/bin/nix-env", "-p")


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
        nixgc.process,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    assert (
        nixgc.expire_generations(profile, "7", "7d", dry_run=False, as_user="admin")
        == 0
    )
    assert calls[0][:7] == (
        "sudo",
        "-u",
        "admin",
        "-H",
        "env",
        "NIX_CONFIG=min-free = 0",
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

    monkeypatch.setattr(nixgc.process, "run", run)
    assert nixgc.expire_generations(profile, "7", "7d", dry_run=False) == 4
    assert len(calls) == 1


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

    def forward(
        argv: tuple[str, ...],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> int:
        """Stand in for the child and record its argv."""
        recorded.append(argv)
        return 0

    monkeypatch.setattr(nixgc.runner, "forward", forward)
    assert nixgc.duperemove(dry_run=dry_run) == 0
    out = capsys.readouterr().out
    if runs:
        assert recorded == [
            ("/bin/duperemove", "-dr", f"--hashfile={hashfile}", str(store))
        ]
        assert hashfile.parent.is_dir()
        assert out == f"duperemove-store: running duperemove on {store}\n"
    else:
        assert recorded == []
        assert out == (
            "duperemove-store: [dry-run] would run duperemove -dr "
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


@_nix_gc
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


@_nix_gc
def test_gc_negative_deadline_disables_the_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A negative deadline disables the bound instead of failing the watch."""
    _stub(tmp_path, "nix-collect-garbage", "sleep 1.3\nexit 4")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NUCLEUS_STORE_LOCK_DEADLINE", "-5")
    assert nixgc.collect_garbage("7d") == 4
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

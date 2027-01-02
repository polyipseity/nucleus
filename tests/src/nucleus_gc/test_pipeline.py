"""Tests for the ordered gc pipeline, its dry-run text, and its failure report."""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process, stream
from nucleus.core.command import command_argv
from nucleus_gc import (
    artifacts,
    caches,
    cli,
    context,
    gitcache,
    logs,
    nixgc,
    steps,
    wallpapers,
)
from tests.src.nucleus_gc.stub import Recorder

"""Public API of this test module (empty)."""
__all__ = ()

"""The cache roots the tool-cache step clears, as ``tool_caches`` resolves them on macOS."""
_TOOL_CACHE_DIRS = (
    (".bun", "install", "cache"),
    ("Library", "Caches", "cargo-binstall"),
    (".rustup", "tmp"),
    ("Library", "Caches", "uv"),
)

"""Every capability flag in its disabling form."""
DISABLE = (
    "--no-tool-cache-gc",
    "--no-git-cache-gc",
    "--no-hm-gc",
    "--no-system-gc",
    "--no-nix-artifacts-gc",
    "--no-nix-gc",
    "--no-duperemove-gc",
    "--no-ollama-gc",
    "--no-sccache-gc",
    "--no-wallpaper-gc",
    "--no-vm-gc",
    "--no-vm-data-gc",
    "--no-log-gc",
    "--no-journald-gc",
    "--no-scoop-gc",
)


class Clearer:
    """Removes every entry the command attempts, so a real run is never inert."""

    def __init__(self) -> None:
        """Start with an empty recording."""
        self.calls: list[Path] = []

    def __call__(self, path: Path, *, recursive: bool = False) -> bool:
        """Record one removal and make it real; ``recursive`` keeps the signature."""
        self.calls.append(path)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return True

    def remove_entries(self, paths: Sequence[Path]) -> tuple[int, tuple[Path, ...]]:
        """Remove every entry in bulk and report every removal as confirmed."""
        entries = tuple(paths)
        for path in entries:
            self.calls.append(path)
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        return (len(entries), ())


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("gc", arguments, frozenset(), {}))


def _done_line(lines: list[str]) -> bool:
    """Return whether the final line is the elapsed closing ``done`` line."""
    return lines[-1].startswith("GC: done in ")


def _seed_tool_caches(home: Path) -> tuple[Path, ...]:
    """Create one non-empty entry inside each cache root, returning the roots."""
    roots: list[Path] = []
    for parts in _TOOL_CACHE_DIRS:
        root = home.joinpath(*parts)
        entry = root / "nested" / "marker"
        entry.parent.mkdir(parents=True)
        entry.write_text("", encoding="utf-8")
        roots.append(root)
    return tuple(roots)


def test_tool_cache_dry_run_removes_nothing(
    repo: Path,
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run over a real cache tree leaves every entry and deletes nothing."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    roots = _seed_tool_caches(home)
    arguments = tuple(token for token in DISABLE if token != "--no-tool-cache-gc")
    assert _run(*arguments, "--dry-run") == 0
    lines = capsys.readouterr().out.splitlines()
    assert "tool caches: [dry-run] would clear tool caches" in lines
    assert any(line.startswith("✓ tool caches done in ") for line in lines)
    assert _done_line(lines)
    assert removal.calls == []
    for root in roots:
        assert (root / "nested" / "marker").is_file()


def test_a_real_run_clears_the_seeded_tool_caches(
    repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``--dry-run`` every seeded entry goes, so the dry run is not inert."""
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    monkeypatch.setattr(caches.shutil, "which", lambda _name: None)
    clearer = Clearer()
    monkeypatch.setattr(caches.deletion, "remove_entries", clearer.remove_entries)
    roots = _seed_tool_caches(home)
    arguments = tuple(token for token in DISABLE if token != "--no-tool-cache-gc")
    assert _run(*arguments) == 0
    assert [path.parent for path in clearer.calls] == list(roots)
    for root in roots:
        assert list(root.iterdir()) == []


def _forbid(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Make each named pipeline step fail the test when it runs."""

    def refuse(*_arguments: object, **_options: object) -> int:
        """Fail the test when a step that must stay off is reached."""
        raise AssertionError("step must not run")

    for name in names:
        if "." in name:
            module, attribute = name.split(".")
            monkeypatch.setattr(getattr(steps, module), attribute, refuse)
        else:
            monkeypatch.setattr(steps, name, refuse)


def test_nix_store_subcommand_sets_min_free_zero_and_reports_no_profile_no_op(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The daily store job keeps the caller's Nix settings and sets min-free = 0."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setattr(context, "system_profile", lambda: None)
    monkeypatch.setenv("NIX_CONFIG", "sandbox = false\nmin-free = 16000000000")
    seen: list[dict[str, object]] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the collector child options and answer success."""
        seen.append(options)
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(nixgc.stream, "run", run)
    assert _run("nix-store") == 0
    env = seen[0]["env"]
    assert isinstance(env, dict)
    config = env["NIX_CONFIG"]
    assert isinstance(config, str)
    lines = config.splitlines()
    assert "min-free = 0" in lines
    assert "min-free = 16000000000" not in lines
    assert "sandbox = false" in lines
    assert isinstance(seen[0]["watch"], stream.LockWatch)
    out = capsys.readouterr().out
    assert "no system profile is present, system generation expiry is a no-op" in out
    assert "skipping" not in out


def test_everything_disabled_dry_run(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every disabled flag still closes its frame and the run closes done."""
    assert _run(*DISABLE, "--dry-run") == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    for step in steps.GC_STEPS:
        assert (
            sum(line.startswith(f"✓ {step.identity.name} done in ") for line in lines)
            == 1
        )
    assert "not applicable" not in captured.out
    assert _done_line(lines)


def test_the_standalone_command_frames_all_fifteen_steps_and_closes_once(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The standalone pipeline frames every roster step and closes with one summary."""
    monkeypatch.setattr(context, "system_profile", lambda: None)
    monkeypatch.setattr(steps, "_hm_profile", lambda _home, _username: None)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    monkeypatch.setattr(caches, "journald_available", lambda: False)
    assert _run("--dry-run") == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    for step in steps.GC_STEPS:
        assert (
            sum(line.startswith(f"✓ {step.identity.name} done in ") for line in lines)
            == 1
        )
    assert "not applicable" not in captured.out
    assert sum(line.startswith("GC: done in ") for line in lines) == 1
    assert captured.err == ""
    assert _done_line(lines)


def test_scoop_flag_reports_that_it_did_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A disabled Scoop step closes its frame and writes no error."""
    assert _run(*DISABLE, "--dry-run") == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    lines = captured.out.splitlines()
    assert any(line.startswith("✓ Scoop done in ") for line in lines)
    assert "not applicable" not in captured.out


def test_dry_run_names_every_step_in_order(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run prints one line per step, in execution order."""
    seen: list[bool] = []

    def vm_step(_root: object, *, dry_run: bool, data: bool) -> int:
        """Record the VM step's dry-run mode and succeed."""
        seen.append(dry_run)
        return 0

    monkeypatch.setattr(artifacts, "vm_artifacts", vm_step)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    # WHY the scoop flag: the step exists only on Windows, so leaving it on
    # would add a line this order does not list on that host and nothing else.
    assert _run("--dry-run", "--no-system-gc", "--no-hm-gc", "--no-scoop-gc") == 0
    assert seen == [True]
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if "[dry-run]" in line] == [
        "Nix artifacts: [dry-run] would remove stale Nix build result symlinks",
        "store GC: [dry-run] would run nix-collect-garbage --delete-older-than 7d",
        "wallpapers: [dry-run] would remove stale wallpapers",
        "tool caches: [dry-run] would clear tool caches",
        "git cache: [dry-run] would remove stale .git cache/state files in ~/dev",
        "AI models: [dry-run] would gc stale Ollama models",
        "sccache: [dry-run] would clear sccache cache",
        "logs: [dry-run] would rotate managed logs",
        "journald: [dry-run] would vacuum journald logs older than 7d",
    ]
    assert not any("not applicable" in line for line in lines)
    assert any(line.startswith("✓ store dedupe done in ") for line in lines)
    assert any(line.startswith("✓ user pass done in ") for line in lines)
    assert _done_line(lines)


def test_failed_steps_are_summarised_and_exit_nonzero(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each failing step prints its cross result and the summary names it once."""
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(nixgc, "collect_garbage", lambda _expiry: 1)
    monkeypatch.setattr(artifacts, "vm_artifacts", lambda _root, *, dry_run, data: 2)
    monkeypatch.setattr(logs, "rotate_and_expire", lambda _root, _flags, **_kwargs: 3)
    arguments = tuple(
        token
        for token in DISABLE
        if token not in ("--no-nix-gc", "--no-vm-gc", "--no-log-gc")
    )
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        "GC: error: failed steps: store GC, VM artifacts, logs",
    ]
    lines = captured.out.splitlines()
    assert "✗ store GC nix-collect-garbage exited 1, expiry 7d" in lines
    assert "✗ VM artifacts vm-artifacts exited 2" in lines
    assert "✗ logs logs exited 3" in lines
    assert "GC: done" not in captured.out


def test_user_only_pass_skips_root_steps(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dispatched user pass never touches the store or the system journal."""
    monkeypatch.setenv("NUCLEUS_GC_USER_ONLY", "true")
    _forbid(
        monkeypatch, "_expire_system", "_expire_home_manager", "nixgc.collect_garbage"
    )
    _forbid(
        monkeypatch,
        "artifacts.nix_build_symlinks",
        "caches.journald",
        "nixgc.duperemove",
    )
    called: list[str] = []

    def record(name: str) -> object:
        """Return a callback that records the call and succeeds."""
        return lambda *_arguments, **_options: called.append(name) or 0

    monkeypatch.setattr(wallpapers, "stale", record("wallpapers"))
    monkeypatch.setattr(caches, "tool_caches", record("tools"))
    monkeypatch.setattr(gitcache, "sweep", record("git"))
    monkeypatch.setattr(caches, "ollama", record("ollama"))
    monkeypatch.setattr(caches, "sccache", record("sccache"))
    monkeypatch.setattr(artifacts, "vm_artifacts", record("vm"))
    monkeypatch.setattr(logs, "rotate_and_expire", record("logs"))
    arguments = tuple(
        token
        for token in DISABLE
        if token
        not in (
            "--no-wallpaper-gc",
            "--no-tool-cache-gc",
            "--no-git-cache-gc",
            "--no-ollama-gc",
            "--no-sccache-gc",
            "--no-vm-gc",
            "--no-log-gc",
        )
    )
    assert _run(*arguments) == 0
    assert called == ["wallpapers", "tools", "git", "ollama", "sccache", "vm", "logs"]


def test_root_scheduler_runs_duperemove_then_the_user_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The root pass deduplicates, dispatches, then leaves the user steps alone."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    order: list[str] = []
    monkeypatch.setattr(
        nixgc, "duperemove", lambda *, dry_run: order.append("duperemove") or 0
    )

    def dispatch(_root: object, _arguments: object) -> int:
        """Record the dispatched user pass and succeed."""
        order.append("dispatch")
        return 0

    monkeypatch.setattr(
        steps, "_dispatch_user", lambda root, args, _prefix: dispatch(root, args)
    )
    _forbid(monkeypatch, "wallpapers.stale", "caches.tool_caches", "gitcache.sweep")
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 0
    assert order == ["duperemove", "dispatch"]
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("✓ store dedupe done in ") for line in lines)
    assert any(line.startswith("✓ user pass done in ") for line in lines)
    assert _done_line(lines)


def test_root_scheduler_records_a_failed_user_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed dispatched pass fails its step and the run exits 1 without done."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    monkeypatch.setattr(nixgc, "duperemove", lambda *, dry_run: 0)
    monkeypatch.setattr(steps, "_dispatch_user", lambda _root, _arguments, _prefix: 5)
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert "✗ user pass user pass exited 5" in captured.out.splitlines()
    assert captured.err.splitlines() == ["GC: error: failed steps: user pass"]
    assert "GC: done" not in captured.out


def test_system_expiry_failure_is_recorded(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing system generation expiry fails its step and exits 1."""
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    system = tmp_path / "system"
    system.write_text("")
    monkeypatch.setattr(context, "SYSTEM_PROFILES", (system,))
    monkeypatch.setattr(nixgc, "expire_generations", lambda *args, **kwargs: 4)
    arguments = tuple(token for token in DISABLE if token != "--no-system-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert "✗ system generations nix-env exited 4" in captured.out.splitlines()
    assert captured.err.splitlines() == [
        "GC: error: failed steps: system generations",
    ]


def test_root_scheduler_forwards_pre_command_flags_to_the_user_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-command dry run reaches the user pass before post-command flags."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    recorded: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the dispatched argv instead of running it."""
        recorded.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(steps.stream, "run", run)
    invocation = Invocation("gc", DISABLE, frozenset(), {}, prefix=(("dry-run", True),))
    assert cli.main(invocation) == 0
    (dispatch,) = recorded
    assert dispatch[11:] == command_argv(repo / "src", "gc", "--dry-run", *DISABLE)


def test_root_scheduler_forwards_its_flags_to_the_user_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root-scheduled dry run re-runs the user pass as a dry run too."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    recorded: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the dispatched argv instead of running it."""
        recorded.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(steps.stream, "run", run)
    arguments = (*DISABLE, "--dry-run")
    assert _run(*arguments) == 0
    (dispatch,) = recorded
    assert dispatch[:11] == (
        "sudo",
        "-n",
        "-u",
        "admin",
        "-H",
        "env",
        "NUCLEUS_GC_USER_ONLY=true",
        f"NUCLEUS_REPO_ROOT={repo}",
        f"REPO_ROOT={repo}",
        (
            "NIX_CONFIG=experimental-features = dynamic-derivations flakes "
            "nix-command\nmin-free = 0"
        ),
        "NUCLEUS_NONINTERACTIVE=1",
    )
    assert dispatch[11:] == command_argv(repo / "src", "gc", *arguments)


def test_user_pass_child_keeps_its_own_gc_label(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dispatched gc pass runs unlabelled so its own lines stand once."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    labels: list[object] = []

    def run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record the child label and answer success."""
        labels.append(options["label"])
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(steps.stream, "run", run)
    assert steps._dispatch_user(repo, (), ("sudo", "-n")) == 0
    assert labels == [""]


def test_dispatched_pass_keeps_a_spaced_argument_whole(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An argument carrying a space stays a single argv entry."""
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    recorded: list[tuple[str, ...]] = []

    def run(argv: Sequence[str], **_options: object) -> process.Completed:
        """Record the dispatched argv instead of running it."""
        recorded.append(tuple(argv))
        return process.Completed(argv=tuple(argv), returncode=0, stdout="", stderr="")

    monkeypatch.setattr(steps.stream, "run", run)
    assert steps._dispatch_user(repo, ("--note", "two words"), ("sudo", "-n")) == 0
    assert recorded[0][-2:] == ("--note", "two words")


def test_home_manager_expiry_failure_is_recorded(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing HM generation expiry fails its step and exits 1."""
    home = tmp_path / "home"
    profile = home / ".local" / "state" / "nix" / "profiles" / "home-manager"
    profile.parent.mkdir(parents=True)
    profile.write_text("")
    # WHY both home variables: POSIX expands ``~`` from ``HOME`` and ``ntpath``
    # from ``USERPROFILE``, so a suite that set only ``HOME`` read the real
    # profile on the Windows runner.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(context, "login_name", lambda: "admin")
    monkeypatch.setattr(nixgc, "expire_generations", lambda *args, **kwargs: 4)
    arguments = tuple(token for token in DISABLE if token != "--no-hm-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert "✗ home generations nix-env exited 4" in captured.out.splitlines()
    assert captured.err.splitlines() == [
        "GC: error: failed steps: home generations",
    ]


def test_journald_runs_after_the_user_pass(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The journal is vacuumed by whichever pass reaches it, never twice."""
    seen: list[str] = []
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    monkeypatch.setattr(caches, "journald", lambda expiry: seen.append(expiry))
    arguments = tuple(token for token in DISABLE if token != "--no-journald-gc")
    assert _run(*arguments) == 0
    assert seen == ["7d"]


def test_wallpaper_and_cache_steps_receive_real_runs(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without ``--dry-run`` the mutating steps actually run."""
    called: list[str] = []
    monkeypatch.setattr(wallpapers, "stale", lambda _root: called.append("wallpapers"))
    monkeypatch.setattr(caches, "tool_caches", lambda: called.append("tools"))
    monkeypatch.setattr(
        gitcache, "sweep", lambda home, *, dry_run: called.append("git")
    )
    monkeypatch.setattr(caches, "ollama", lambda _root: called.append("ollama") or 0)
    monkeypatch.setattr(caches, "sccache", lambda: called.append("sccache"))
    arguments = tuple(
        token
        for token in DISABLE
        if token
        not in (
            "--no-wallpaper-gc",
            "--no-tool-cache-gc",
            "--no-git-cache-gc",
            "--no-ollama-gc",
            "--no-sccache-gc",
        )
    )
    assert _run(*arguments) == 0
    assert called == ["wallpapers", "tools", "git", "ollama", "sccache"]


def test_ollama_failure_fails_its_step(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing delegated ai sync fails its step and the run exits 1."""
    monkeypatch.setattr(caches, "ollama", lambda _root: 7)
    arguments = tuple(token for token in DISABLE if token != "--no-ollama-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert "✗ AI models ai sync exited 7" in captured.out.splitlines()
    assert captured.err.splitlines() == ["GC: error: failed steps: AI models"]
    assert "GC: done" not in captured.out


def test_duperemove_failure_is_summarised(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed weekly deduplication is a failed step, not an abort."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    monkeypatch.setattr(nixgc, "duperemove", lambda *, dry_run: 1)
    monkeypatch.setattr(steps, "_dispatch_user", lambda _root, _arguments, _prefix: 0)
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        "GC: error: failed steps: store dedupe"
    )


def test_cargo_cache_failure_fails_its_step_and_later_steps_run(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing cargo-cache fails only the tool caches step."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    (home / ".cargo").mkdir()
    monkeypatch.setattr(
        caches.shutil,
        "which",
        lambda name: "/bin/cargo-cache" if name == "cargo-cache" else None,
    )
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=2, stdout="", stderr=""
        ),
    )
    later: list[str] = []
    monkeypatch.setattr(
        gitcache, "sweep", lambda _home, *, dry_run: later.append("git") or 0
    )
    arguments = tuple(
        token
        for token in DISABLE
        if token not in ("--no-tool-cache-gc", "--no-git-cache-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["git"]
    captured = capsys.readouterr()
    assert "tool caches: error: cargo-cache gc exited 2" in captured.err.splitlines()
    assert any(line.startswith("✗ tool caches ") for line in captured.out.splitlines())
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: tool caches"


def test_bun_cache_survivors_fail_its_step_with_count_and_directory(
    repo: Path,
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A surviving bun cache entry fails the tool caches step with its details."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: True)
    removal.result = False
    cache = home / ".bun" / "install" / "cache"
    cache.mkdir(parents=True)
    (cache / "entry").write_text("")
    later: list[str] = []
    monkeypatch.setattr(
        gitcache, "sweep", lambda _home, *, dry_run: later.append("git") or 0
    )
    arguments = tuple(
        token
        for token in DISABLE
        if token not in ("--no-tool-cache-gc", "--no-git-cache-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["git"]
    captured = capsys.readouterr()
    assert (
        f"tool caches: error: failed to clear bun install cache at '{cache}', "
        "1 of 1 entries not confirmed removed, remaining: entry"
        in captured.err.splitlines()
    )
    assert "✗ tool caches cache cleanup recorded 1 failure" in captured.out.splitlines()
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: tool caches"


def test_journald_failure_fails_its_step_and_later_steps_run(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing journalctl vacuum fails only the journald step."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: True)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=5, stdout="", stderr=""
        ),
    )
    later: list[str] = []
    monkeypatch.setattr(caches, "scoop", lambda: later.append("scoop") or 0)
    arguments = tuple(
        token for token in DISABLE if token not in ("--no-journald-gc", "--no-scoop-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["scoop"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert "✗ journald journalctl exited 5" in lines
    assert any(line.startswith("✓ Scoop done in ") for line in lines)
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: journald"


def test_ai_sync_failure_fails_its_step_and_later_steps_run(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failing ai sync fails only the ai models step."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(caches, "ollama", lambda _root: 7)
    later: list[str] = []
    monkeypatch.setattr(caches, "sccache", lambda: later.append("sccache") or 0)
    arguments = tuple(
        token for token in DISABLE if token not in ("--no-ollama-gc", "--no-sccache-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["sccache"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert "✗ AI models ai sync exited 7" in lines
    assert any(line.startswith("✓ sccache done in ") for line in lines)
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: AI models"


def test_scoop_cleanup_failure_fails_its_step(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing scoop cleanup fails its step and exits 1."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: True)
    monkeypatch.setattr(caches, "scoop", lambda: 9)
    arguments = tuple(token for token in DISABLE if token != "--no-scoop-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert "✗ Scoop scoop cleanup exited with code 9" in captured.out.splitlines()
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: Scoop"


def test_expected_stopped_sccache_server_prints_no_error(
    repo: Path,
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The no-server sccache stop is success and never logs sccache's error."""
    del repo, removal
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    cache = home / "sccache"
    cache.mkdir()
    (cache / "entry").write_text("")
    monkeypatch.setenv("SCCACHE_DIR", str(cache))
    monkeypatch.setattr(
        caches.shutil,
        "which",
        lambda name: "/bin/sccache" if name == "sccache" else None,
    )
    seen: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Answer the stop with the measured sccache 0.18.0 no-server result."""
        seen.append((tuple(argv), options))
        return process.Completed(
            argv=tuple(argv),
            returncode=2,
            stdout="Stopping sccache server...\n",
            stderr="sccache: error: couldn't connect to server\n"
            "sccache: caused by: No such file or directory (os error 2)\n",
        )

    monkeypatch.setattr(caches.stream, "run", run)
    arguments = tuple(token for token in DISABLE if token != "--no-sccache-gc")
    assert _run(*arguments) == 0
    captured = capsys.readouterr()
    assert "sccache: error:" not in captured.out + captured.err
    assert "✓ sccache done in " in captured.out
    assert seen[0][1]["display"] is stream.Display.HIDDEN
    assert seen[0][1]["reason"] is stream.HiddenReason.PROTOCOL


def test_sccache_stop_server_unexpected_status_fails_its_step(
    repo: Path,
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unexpected sccache stop status fails only the sccache step."""
    del repo, removal
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    monkeypatch.setattr(context, "is_windows", lambda: False)
    cache = home / "sccache"
    cache.mkdir()
    (cache / "entry").write_text("")
    monkeypatch.setenv("SCCACHE_DIR", str(cache))
    monkeypatch.setattr(caches.shutil, "which", lambda _name: "/bin/sccache")
    monkeypatch.setattr(
        caches.stream,
        "run",
        lambda argv, **_options: process.Completed(
            argv=tuple(argv), returncode=1, stdout="", stderr="permission denied\n"
        ),
    )
    arguments = tuple(token for token in DISABLE if token != "--no-sccache-gc")
    assert _run(*arguments) == 1
    captured = capsys.readouterr()
    assert (
        "sccache: error: sccache --stop-server exited 1, permission denied"
        in captured.err.splitlines()
    )
    assert "✗ sccache sccache gc exited 1" in captured.out.splitlines()
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: sccache"


def test_log_schema_read_failure_fails_its_step_and_later_steps_run(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed log schema read fails only the logs step."""
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(context, "is_darwin", lambda: False)
    log_dir = repo / "logs"
    monkeypatch.setenv("NUCLEUS_LOG_DIR", str(log_dir))
    monkeypatch.setenv("NUCLEUS_SYSTEM_LOG_DIR", str(log_dir))
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    later: list[str] = []
    monkeypatch.setattr(caches, "journald", lambda expiry: later.append(expiry) or 0)
    arguments = tuple(
        token for token in DISABLE if token not in ("--no-log-gc", "--no-journald-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["7d"]
    captured = capsys.readouterr()
    assert any(
        line.startswith("logs: error: maxSize default unreadable")
        for line in captured.err.splitlines()
    )
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: logs"


def test_failed_user_pass_fails_its_step_and_later_steps_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed user pass records its step and the later journald step runs."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    monkeypatch.setattr(steps, "_dispatch_user", lambda _root, _arguments, _prefix: 5)
    monkeypatch.setattr(caches, "journald_available", lambda: True)
    later: list[str] = []
    monkeypatch.setattr(caches, "journald", lambda expiry: later.append(expiry) or 0)
    arguments = tuple(token for token in DISABLE if token != "--no-journald-gc")
    assert _run(*arguments) == 1
    assert later == ["7d"]
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert "✗ user pass user pass exited 5" in lines
    assert any(line.startswith("✓ journald done in ") for line in lines)
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: user pass"


def test_failed_wallpaper_removal_fails_its_step_and_later_steps_run(
    repo: Path,
    home: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed wallpaper removal fails only the wallpapers step."""
    del repo
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    monkeypatch.setattr(context, "is_root", lambda: False)
    removal.result = False
    output = home / "Pictures" / "wallpapers"
    output.mkdir(parents=True)
    stale = output / "gone.png"
    stale.write_text("")
    later: list[str] = []
    monkeypatch.setattr(caches, "tool_caches", lambda: later.append("tools") or 0)
    arguments = tuple(
        token
        for token in DISABLE
        if token not in ("--no-wallpaper-gc", "--no-tool-cache-gc")
    )
    assert _run(*arguments) == 1
    assert later == ["tools"]
    captured = capsys.readouterr()
    assert (
        f"wallpapers: error: failed to remove stale wallpaper '{stale}'"
        in captured.err.splitlines()
    )
    assert (
        "✗ wallpapers failed to remove 1 stale wallpaper" in captured.out.splitlines()
    )
    assert captured.err.splitlines()[-1] == "GC: error: failed steps: wallpapers"

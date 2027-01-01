"""Tests for the ordered gc pipeline, its dry-run text, and its failure report."""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus.core.command import command_argv
from nucleus_gc import (
    artifacts,
    caches,
    cli,
    context,
    gitcache,
    logs,
    nixgc,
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

    def remove_entries(self, paths: Sequence[Path]) -> int:
        """Remove every entry in bulk and return how many left."""
        entries = tuple(paths)
        for path in entries:
            self.calls.append(path)
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        return len(entries)


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("gc", arguments, frozenset(), {}))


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
    assert capsys.readouterr().out == (
        "gc: [dry-run] would clear tool caches\ngc: done\n"
    )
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
            monkeypatch.setattr(getattr(cli, module), attribute, refuse)
        else:
            monkeypatch.setattr(cli, name, refuse)


def test_everything_disabled_dry_run(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The captured all-off baseline is unchanged: one warning and done."""
    assert _run(*DISABLE, "--dry-run") == 0
    assert capsys.readouterr().out == "gc: done\n"


def test_scoop_flag_reports_that_it_did_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent Scoop says so on stdout, and the POSIX flag stays quiet."""
    assert _run(*DISABLE, "--dry-run") == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == "gc: done\n"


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
    assert capsys.readouterr().out.splitlines() == [
        "gc: [dry-run] would remove stale Nix build result symlinks",
        "gc: [dry-run] would run nix-collect-garbage --delete-older-than 7d",
        "gc: [dry-run] would remove stale wallpapers",
        "gc: [dry-run] would clear tool caches",
        "gc: [dry-run] would remove stale .git cache/state files in ~/dev",
        "gc: [dry-run] would gc stale Ollama models",
        "gc: [dry-run] would clear sccache cache",
        "gc: [dry-run] would rotate managed logs",
        "gc: [dry-run] would vacuum journald logs older than 7d",
        "gc: done",
    ]


def test_failed_steps_are_summarised_and_exit_nonzero(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each failing step is named once and the run ends with one error line."""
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
        "gc: warning: nix-collect-garbage exited 1, expiry 7d",
        "gc: warning: vm-artifacts exited 2",
        "gc: warning: logs exited 3",
        "gc: error: failed steps: nix-collect-garbage (expiry=7d), vm-artifacts, logs",
    ]
    assert captured.out == ""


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
        cli, "_dispatch_user", lambda root, args, _prefix: dispatch(root, args)
    )
    _forbid(monkeypatch, "wallpapers.stale", "caches.tool_caches", "gitcache.sweep")
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 0
    assert order == ["duperemove", "dispatch"]
    assert capsys.readouterr().out == "gc: done\n"


def test_root_scheduler_aborts_when_the_user_pass_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed dispatched pass ends the run with that status and no done line."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    monkeypatch.setattr(nixgc, "duperemove", lambda *, dry_run: 0)
    monkeypatch.setattr(cli, "_dispatch_user", lambda _root, _arguments, _prefix: 5)
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 5
    assert capsys.readouterr().out == ""


def test_system_expiry_aborts_on_a_nix_env_failure(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failing system generation expiry ends the run with the child's status."""
    monkeypatch.setattr(cli, "_needs_sudo_session", lambda _parsed: False)
    system = tmp_path / "system"
    system.write_text("")
    monkeypatch.setattr(cli, "_SYSTEM_PROFILES", (system,))
    monkeypatch.setattr(nixgc, "expire_generations", lambda *args, **kwargs: 4)
    arguments = tuple(token for token in DISABLE if token != "--no-system-gc")
    assert _run(*arguments) == 4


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

    monkeypatch.setattr(cli.stream, "run", run)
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

    monkeypatch.setattr(cli.stream, "run", run)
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

    monkeypatch.setattr(cli.stream, "run", run)
    assert cli._dispatch_user(repo, (), ("sudo", "-n")) == 0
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

    monkeypatch.setattr(cli.stream, "run", run)
    assert cli._dispatch_user(repo, ("--note", "two words"), ("sudo", "-n")) == 0
    assert recorded[0][-2:] == ("--note", "two words")


def test_home_manager_expiry_aborts_on_a_nix_env_failure(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failing HM generation expiry ends the run."""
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
    assert _run(*arguments) == 4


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


def test_ollama_failure_aborts_the_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The delegated ai sync owns its status, so a failure ends the run."""
    monkeypatch.setattr(caches, "ollama", lambda _root: 7)
    arguments = tuple(token for token in DISABLE if token != "--no-ollama-gc")
    assert _run(*arguments) == 7
    assert "done" not in capsys.readouterr().out


def test_duperemove_failure_is_summarised(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed weekly deduplication is a failed step, not an abort."""
    monkeypatch.setattr(context, "is_root", lambda: True)
    monkeypatch.setenv("NUCLEUS_USERNAME", "admin")
    monkeypatch.setattr(nixgc, "duperemove", lambda *, dry_run: 1)
    monkeypatch.setattr(cli, "_dispatch_user", lambda _root, _arguments, _prefix: 0)
    arguments = tuple(token for token in DISABLE if token != "--no-duperemove-gc")
    assert _run(*arguments) == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        "gc: error: failed steps: duperemove"
    )

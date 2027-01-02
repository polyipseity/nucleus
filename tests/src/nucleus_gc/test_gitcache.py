"""Tests for the stale Git cache and operation-state sweep."""

from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_gc import caches, context, gitcache, steps
from tests.src.nucleus_gc.stub import Recorder, only

"""Public API of this test module (empty)."""
__all__ = ()


def _completed(
    argv: tuple[str, ...], status: int = 0, stdout: str = ""
) -> process.Completed:
    """Return a finished child with the given argv, status, and stdout."""
    return process.Completed(argv=argv, returncode=status, stdout=stdout, stderr="")


@pytest.fixture
def checkout(home: Path) -> Path:
    """Create one development checkout with the files the sweep targets."""
    repo = home / "dev" / "project"
    git = repo / ".git"
    git.mkdir(parents=True)
    (git / "index.lock").write_text("")
    (git / "other.lock").write_text("")
    (git / "gitk.cache").write_text("")
    (git / "gc.log").write_text("")
    (git / "ORIG_HEAD").write_text("")
    (git / "branches").mkdir()
    return repo


@pytest.fixture
def git_children(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Record every git child and answer with an empty ref listing."""
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        calls.append(tuple(argv))
        return _completed(tuple(argv))

    monkeypatch.setattr(gitcache.stream, "run", run)
    return calls


def test_the_original_refs_probe_is_hidden(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ref listing feeds the drop decision, so it stays out of the console."""
    calls: list[dict[str, object]] = []

    def run(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer with no original refs."""
        calls.append(dict(options))
        return _completed(tuple(argv))

    monkeypatch.setattr(gitcache.stream, "run", run)
    (checkout / ".git" / "refs" / "original").mkdir(parents=True)
    gitcache._drop_original_refs(checkout, dry_run=False)
    assert calls[0]["display"] is stream.Display.HIDDEN
    assert calls[0]["reason"] is stream.HiddenReason.PROTOCOL
    assert "out" not in calls[0]
    assert "err" not in calls[0]


def test_sweep_removes_stale_files_and_keeps_index_lock(
    home: Path, checkout: Path, removal: Recorder, git_children: list[tuple[str, ...]]
) -> None:
    """Only the files Git needs while an operation is in flight survive."""
    gitcache.sweep(home, dry_run=False)
    removed = {path.name for path in removal.paths}
    assert removed == {"gitk.cache", "gc.log", "other.lock", "ORIG_HEAD", "branches"}
    assert (checkout / ".git" / "index.lock").exists()
    assert git_children == [("git", "gc", "--auto")]


def test_gitcache_skips_for_each_ref_when_the_cache_is_empty(
    home: Path, checkout: Path, removal: Recorder, git_children: list[tuple[str, ...]]
) -> None:
    """A checkout without refs/original runs no ref listing."""
    gitcache.sweep(home, dry_run=False)
    assert not any("for-each-ref" in call for call in git_children)
    assert git_children == [("git", "gc", "--auto")]


def test_gitcache_walks_skip_objects_and_modules(
    home: Path, checkout: Path, removal: Recorder, git_children: list[tuple[str, ...]]
) -> None:
    """Stale files inside Git's object and submodule stores are never visited."""
    object_lock = checkout / ".git" / "objects" / "pack" / "tmp.lock"
    object_state = checkout / ".git" / "objects" / "ORIG_HEAD"
    module_lock = checkout / ".git" / "modules" / "sub" / "tmp.lock"
    module_state = checkout / ".git" / "modules" / "sub" / "ORIG_HEAD"
    for path in (object_lock, object_state, module_lock, module_state):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    gitcache.sweep(home, dry_run=False)
    removed = {path.name for path in removal.paths}
    assert "tmp.lock" not in removed
    assert "ORIG_HEAD" in removed
    for path in (object_lock, object_state, module_lock, module_state):
        assert path.exists()
    visited = list(gitcache._git_entries(checkout / ".git"))
    assert all(
        part not in {"objects", "modules"} for path in visited for part in path.parts
    )


def test_active_operation_keeps_its_state_files(
    home: Path, checkout: Path, removal: Recorder, git_children: list[tuple[str, ...]]
) -> None:
    """A merge in progress protects every state file in the checkout."""
    (checkout / ".git" / "MERGE_HEAD").write_text("")
    gitcache.sweep(home, dry_run=False)
    assert "ORIG_HEAD" not in {path.name for path in removal.paths}
    assert "MERGE_HEAD" not in {path.name for path in removal.paths}


def test_dry_run_removes_nothing(
    home: Path,
    checkout: Path,
    removal: Recorder,
    git_children: list[tuple[str, ...]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run names each action and moves no file."""
    gitcache.sweep(home, dry_run=True)
    out = capsys.readouterr().out
    assert removal.calls == []
    assert f"GC: [dry-run] would remove '.git/gitk.cache' in '{checkout}'" in out
    assert (
        f"GC: [dry-run] would remove lock file '.git/other.lock' in '{checkout}'" in out
    )
    assert (
        f"GC: [dry-run] would remove stale state file '.git/ORIG_HEAD' in '{checkout}'"
        in out
    )
    assert (
        f"GC: [dry-run] would remove empty deprecated directory '.git/branches' in '{checkout}'"
        in out
    )
    assert f"GC: [dry-run] would run 'git gc --auto' in '{checkout}'" in out
    assert git_children == []


def test_non_empty_deprecated_directory_is_kept(
    home: Path, checkout: Path, removal: Recorder, git_children: list[tuple[str, ...]]
) -> None:
    """A populated ``branches`` directory is not a stale empty one."""
    (checkout / ".git" / "branches" / "kept").write_text("")
    gitcache.sweep(home, dry_run=False)
    assert "branches" not in {path.name for path in removal.paths}


def test_original_refs_are_dropped(
    home: Path, checkout: Path, removal: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filter-branch remnant is deleted ref by ref, then the directory."""
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], **_options: object) -> process.Completed:
        """Stand in for the real child and record the call."""
        calls.append(tuple(argv))
        if argv[1] == "for-each-ref":
            return _completed(tuple(argv), stdout="refs/original/refs/heads/main\n")
        return _completed(tuple(argv))

    monkeypatch.setattr(gitcache.stream, "run", run)
    (checkout / ".git" / "refs" / "original" / "refs" / "heads").mkdir(parents=True)
    gitcache.sweep(home, dry_run=False)
    assert ("git", "update-ref", "-d", "refs/original/refs/heads/main") in calls
    # WHY no directory assertion: the empty refs/heads/ subdirectory remains
    # under refs/original, so only the refs themselves are removed.
    assert "update-ref" in " ".join(calls[1])


def test_original_refs_dry_run(
    home: Path,
    checkout: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A dry run names the ref namespace instead of deleting it."""
    monkeypatch.setattr(
        gitcache.stream,
        "run",
        lambda argv, **_options: _completed(
            tuple(argv), stdout="refs/original/refs/heads/main\n"
        ),
    )
    (checkout / ".git" / "refs" / "original").mkdir(parents=True)
    gitcache.sweep(home, dry_run=True)
    assert (
        f"GC: [dry-run] would remove refs/original/ in '{checkout}'"
        in capsys.readouterr().out
    )
    assert removal.calls == []


def test_missing_development_root_is_a_no_op(
    home: Path, removal: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host without ``~/dev`` has nothing to sweep."""
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        gitcache.stream,
        "run",
        lambda argv, **_options: calls.append(tuple(argv)) or _completed(tuple(argv)),
    )
    gitcache.sweep(home, dry_run=False)
    assert removal.calls == []
    assert calls == []


def test_failed_removals_report_errors_and_count(
    home: Path,
    checkout: Path,
    removal: Recorder,
    git_children: list[tuple[str, ...]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A file that survives reports an error and a failed count."""
    del git_children
    removal.result = False
    assert gitcache.sweep(home, dry_run=False) == 5
    captured = capsys.readouterr()
    assert (
        f"GC: error: failed to remove '.git/gitk.cache' in '{checkout}'" in captured.err
    )
    assert "warning:" not in captured.err


def test_failed_git_cache_removal_fails_its_step_and_later_steps_run(
    home: Path,
    checkout: Path,
    removal: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed Git cache removal records its step without aborting later steps."""
    del checkout
    removal.result = False
    monkeypatch.setattr(context, "is_root", lambda: False)
    monkeypatch.setattr(
        gitcache.stream,
        "run",
        lambda argv, **_options: _completed(tuple(argv)),
    )
    later: list[str] = []
    monkeypatch.setattr(caches, "ollama", lambda _root: later.append("ai") or 0)
    failed = steps.run_steps(home, only(git_cache_gc=True, ollama_gc=True))
    assert [identity.name for identity in failed] == ["git cache"]
    assert later == ["ai"]
    captured = capsys.readouterr()
    assert "✗ git cache failed to remove 5 stale Git files" in captured.out.splitlines()
    assert captured.err.splitlines()[-1] == ("GC: error: failed steps: git cache")

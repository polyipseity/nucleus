"""Stale Git cache and state cleanup across the development checkouts.

The sweep walks ``~/dev`` for ``.git`` directories and drops the files Git only
needs while an operation is in flight. Every removal is recoverable, and an
in-flight merge, rebase, bisect, cherry-pick, or revert is never touched.
"""

import os
from collections.abc import Iterator
from pathlib import Path

from nucleus.core import stream
from nucleus.core.identity import GC
from nucleus_gc import console, context, deletion

"""Public API of this module."""
__all__ = ("sweep",)

"""The directory whose checkouts the sweep covers."""
_DEV = "dev"

"""The markers that mean a Git operation is in flight in the checkout."""
_ACTIVE_MARKERS = (
    ".git/MERGE_HEAD",
    ".git/rebase-merge",
    ".git/rebase-apply",
    ".git/BISECT_LOG",
    ".git/CHERRY_PICK_HEAD",
    ".git/REVERT_HEAD",
)

"""The two cache files the GUI and Git keep beside a checkout."""
_CACHE_FILES = (".git/gitk.cache", ".git/gc.log")

"""The directory Git deprecated and the sweep drops when it is empty."""
_DEPRECATED = (".git/branches", ".git/remotes")

"""The state-file suffixes Git only needs while an operation is running."""
_STATE_SUFFIXES = ("_HEAD",)

"""The state-file names and prefixes Git only needs during an operation."""
_STATE_PREFIXES = ("BISECT_", "AUTO_MERGE", "SQUASH_MSG")

"""The ref namespace a filter-branch run leaves behind."""
_ORIGINAL_REFS = "refs/original/"

"""The Git store directories the cache sweep never descends into."""
_SKIPPED_DIRS = frozenset({"objects", "modules"})


def sweep(home: Path, *, dry_run: bool) -> int:
    """Clean every ``.git`` directory under ``home``/``dev``.

    Returns how many removals failed, zero when every stale file went.
    """
    dev_root = home / _DEV
    if not dev_root.is_dir():
        return 0
    failures = 0
    for git_dir in _git_dirs(dev_root):
        failures += _clean_repository(git_dir.parent, dry_run=dry_run)
    return failures


def _clean_repository(repo: Path, *, dry_run: bool) -> int:
    """Clean one checkout, returning how many removals failed."""
    failures = 0
    for relative in _CACHE_FILES:
        path = repo / relative
        if not path.is_file():
            continue
        if dry_run:
            console.dry_run(f"would remove '{relative}' in '{repo}'")
        elif not deletion.remove(path):
            console.error_line(f"failed to remove '{relative}' in '{repo}'")
            failures += 1
    for lock in sorted(
        path
        for path in _git_entries(repo / ".git")
        if path.name.endswith(".lock") and path.name != "index.lock"
    ):
        # WHY: index.lock protects a concurrent Git process, never stale.
        relative = lock.relative_to(repo).as_posix()
        if dry_run:
            console.dry_run(f"would remove lock file '{relative}' in '{repo}'")
        elif not deletion.remove(lock):
            console.error_line(f"failed to remove lock file '{relative}' in '{repo}'")
            failures += 1
    if not any((repo / marker).exists() for marker in _ACTIVE_MARKERS):
        for state in _state_files(repo):
            relative = state.relative_to(repo).as_posix()
            if dry_run:
                console.dry_run(
                    f"would remove stale state file '{relative}' in '{repo}'"
                )
            elif not deletion.remove(state):
                console.error_line(
                    f"failed to remove stale state file '{relative}' in '{repo}'"
                )
                failures += 1
    for relative in _DEPRECATED:
        directory = repo / relative
        if not directory.is_dir() or any(directory.iterdir()):
            continue
        if dry_run:
            console.dry_run(
                f"would remove empty deprecated directory '{relative}' in '{repo}'"
            )
        elif not deletion.remove(directory, recursive=True):
            console.error_line(
                f"failed to remove empty deprecated directory '{relative}' in '{repo}'"
            )
            failures += 1
    failures += _drop_original_refs(repo, dry_run=dry_run)
    if dry_run:
        console.dry_run(f"would run 'git gc --auto' in '{repo}'")
    else:
        # WHY best effort: the checkout may be mid-operation or read-only, and
        # a repository that cannot be packed must not fail the GC run.
        context.child(
            ("git", "gc", "--auto"),
            display=stream.Display.LIVE,
            label=GC.name,
            cwd=repo,
            check=False,
        )
    return failures


def _drop_original_refs(repo: Path, *, dry_run: bool) -> int:
    """Drop ``refs/original/`` and its now-empty directory when it has refs."""
    if not _original_refs_possible(repo):
        return 0
    listed = context.child(
        ("git", "for-each-ref", "--format=%(refname)", _ORIGINAL_REFS),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label=GC.name,
        cwd=repo,
        check=False,
    )
    refs = tuple(line for line in listed.stdout.splitlines() if line)
    if not any(ref.startswith(_ORIGINAL_REFS) for ref in refs):
        return 0
    if dry_run:
        console.dry_run(f"would remove {_ORIGINAL_REFS} in '{repo}'")
        return 0
    for ref in refs:
        if ref.startswith(_ORIGINAL_REFS):
            # WHY best effort: a concurrent collector may have dropped the same ref.
            context.child(
                ("git", "update-ref", "-d", ref),
                display=stream.Display.LIVE,
                label=GC.name,
                cwd=repo,
                check=False,
            )
    directory = repo / ".git" / "refs" / "original"
    if not directory.is_dir() or any(directory.iterdir()):
        return 0
    if not deletion.remove(directory, recursive=True):
        console.error_line(f"failed to remove empty '{_ORIGINAL_REFS}' in '{repo}'")
        return 1
    return 0


def _original_refs_possible(repo: Path) -> bool:
    """Return whether the checkout can hold a ref under ``refs/original/``."""
    git = repo / ".git"
    if (git / "refs" / "original").exists():
        return True
    packed = git / "packed-refs"
    if not packed.is_file():
        return False
    return _ORIGINAL_REFS.encode("utf-8") in packed.read_bytes()


def _state_files(repo: Path) -> Iterator[Path]:
    """Yield the operation-state files Git leaves behind after a clean finish."""
    for path in _git_entries(repo / ".git"):
        name = path.name
        if name.endswith(_STATE_SUFFIXES) or name.startswith(_STATE_PREFIXES):
            yield path


def _git_entries(git_dir: Path) -> Iterator[Path]:
    """Yield files under ``git_dir`` without descending into object stores."""
    for directory, children, files in os.walk(git_dir):
        base = Path(directory)
        for name in sorted(files):
            yield base / name
        children[:] = sorted(child for child in children if child not in _SKIPPED_DIRS)


def _git_dirs(root: Path) -> Iterator[Path]:
    """Yield every ``.git`` directory under ``root`` without descending into one."""
    for directory, children, _files in os.walk(root):
        if ".git" in children:
            yield Path(directory) / ".git"
            children.remove(".git")

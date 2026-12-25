"""Stale Git cache and state cleanup across the development checkouts.

The sweep walks ``~/dev`` for ``.git`` directories and drops the files Git only
needs while an operation is in flight. Every removal is recoverable, and an
in-flight merge, rebase, bisect, cherry-pick, or revert is never touched.
"""

import os
import sys
from collections.abc import Iterator
from pathlib import Path

from nucleus.core import stream
from nucleus_gc import console, deletion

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


def sweep(home: Path, *, dry_run: bool) -> None:
    """Clean every ``.git`` directory under ``home``/``dev``."""
    dev_root = home / _DEV
    if not dev_root.is_dir():
        return
    for git_dir in _git_dirs(dev_root):
        _clean_repository(git_dir.parent, dry_run=dry_run)


def _clean_repository(repo: Path, *, dry_run: bool) -> None:
    """Clean one checkout."""
    for relative in _CACHE_FILES:
        path = repo / relative
        if not path.is_file():
            continue
        if dry_run:
            console.dry_run(f"would remove '{relative}' in '{repo}'")
        elif not deletion.remove(path):
            console.warn(f"failed to remove '{relative}' in '{repo}'")
    for lock in sorted((repo / ".git").rglob("*.lock")):
        if lock.name == "index.lock" or not lock.is_file():
            # WHY: index.lock protects a concurrent Git process, never stale.
            continue
        relative = lock.relative_to(repo).as_posix()
        if dry_run:
            console.dry_run(f"would remove lock file '{relative}' in '{repo}'")
        elif not deletion.remove(lock):
            console.warn(f"failed to remove lock file '{relative}' in '{repo}'")
    if not any((repo / marker).exists() for marker in _ACTIVE_MARKERS):
        for state in _state_files(repo):
            relative = state.relative_to(repo).as_posix()
            if dry_run:
                console.dry_run(
                    f"would remove stale state file '{relative}' in '{repo}'"
                )
            elif not deletion.remove(state):
                console.warn(
                    f"failed to remove stale state file '{relative}' in '{repo}'"
                )
    for relative in _DEPRECATED:
        directory = repo / relative
        if not directory.is_dir() or any(directory.iterdir()):
            continue
        if dry_run:
            console.dry_run(
                f"would remove empty deprecated directory '{relative}' in '{repo}'"
            )
        elif not deletion.remove(directory, recursive=True):
            console.warn(
                f"failed to remove empty deprecated directory '{relative}' in '{repo}'"
            )
    _drop_original_refs(repo, dry_run=dry_run)
    if dry_run:
        console.dry_run(f"would run 'git gc --auto' in '{repo}'")
    else:
        # WHY best effort: the checkout may be mid-operation or read-only, and
        # a repository that cannot be packed must not fail the GC run.
        stream.run(
            ("git", "gc", "--auto"),
            display=stream.Display.LIVE,
            label="gc",
            cwd=repo,
            check=False,
        )


def _drop_original_refs(repo: Path, *, dry_run: bool) -> None:
    """Drop ``refs/original/`` and its now-empty directory when it has refs."""
    listed = stream.run(
        ("git", "for-each-ref", "--format=%(refname)", _ORIGINAL_REFS),
        display=stream.Display.LIVE,
        label="gc",
        out=sys.stderr,
        err=sys.stderr,
        cwd=repo,
        check=False,
    )
    refs = tuple(line for line in listed.stdout.splitlines() if line)
    if not any(ref.startswith(_ORIGINAL_REFS) for ref in refs):
        return
    if dry_run:
        console.dry_run(f"would remove {_ORIGINAL_REFS} in '{repo}'")
        return
    for ref in refs:
        if ref.startswith(_ORIGINAL_REFS):
            # WHY best effort: a concurrent collector may have dropped the same ref.
            stream.run(
                ("git", "update-ref", "-d", ref),
                display=stream.Display.LIVE,
                label="gc",
                cwd=repo,
                check=False,
            )
    directory = repo / ".git" / "refs" / "original"
    if not directory.is_dir() or any(directory.iterdir()):
        return
    if not deletion.remove(directory, recursive=True):
        console.warn(f"failed to remove empty '{_ORIGINAL_REFS}' in '{repo}'")


def _state_files(repo: Path) -> Iterator[Path]:
    """Yield the operation-state files Git leaves behind after a clean finish."""
    for path in sorted((repo / ".git").rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if name.endswith(_STATE_SUFFIXES) or name.startswith(_STATE_PREFIXES):
            yield path


def _git_dirs(root: Path) -> Iterator[Path]:
    """Yield every ``.git`` directory under ``root`` without descending into one."""
    for directory, children, _files in os.walk(root):
        if ".git" in children:
            yield Path(directory) / ".git"
            children.remove(".git")

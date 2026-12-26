"""Discovering the files a step reads, and asking git what it ignores.

Two kinds of list reach a step. A tracked list is ``git ls-files``, already
free of ignored paths, so no gitignore filter runs on it and this module does
not repeat the query. A walked list scans the working tree, which does see
untracked files, so it goes through the gitignore filter.

Traversal order is part of the contract: the walk visits entries in directory
order and recurses as it meets a directory, and a rule that prints findings in
that order needs the same walk rather than a sort.
"""

import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from nucleus.core import stream
from nucleus.core.process import Completed
from nucleus.core.steps.child import ChildContext

"""Public API of this module."""
__all__ = ("Tree", "TreeError", "split_lines")

"""The label every tree probe command line carries."""
_LABEL = "tree"

"""How many paths one ``git check-ignore`` child receives."""
_CHUNK = 512


class TreeError(Exception):
    """A file list or a file the rule must read could not be produced."""


def split_lines(text: str) -> tuple[str, ...]:
    """Split ``text`` into physical records.

    A record ends at a newline, and a last line with no newline is still a
    record. ``str.splitlines`` is not this splitter: it also breaks on form
    feed and the Unicode line separators, which would move a line number under a
    reader that counts physical lines.
    """
    if not text:
        return ()
    parts = text.split("\n")
    if parts[-1] == "":
        parts.pop()
    return tuple(parts)


@dataclass(frozen=True, slots=True)
class Tree:
    """The checkout a step reads and the child settings its git calls use."""

    root: Path
    environment: Mapping[str, str]
    timeout: float | None

    @classmethod
    def of(cls, context: ChildContext) -> Tree:
        """Return the tree ``context`` names, with its child environment and deadline."""
        return cls(
            root=context.repo_root,
            environment=context.environment(),
            timeout=context.remaining(),
        )

    def tracked(self, *pathspecs: str) -> tuple[str, ...]:
        """Return the paths ``git ls-files`` reports, in its order.

        A pathspec narrows the list through ``git ls-files``'s own pathspec
        arguments. Ignored paths never appear: ``ls-files`` reads the index, so
        no extra gitignore filter is needed.
        """
        argv = ["git", "-C", str(self.root), "ls-files"]
        if pathspecs:
            argv += ["--", *pathspecs]
        completed = self._git(tuple(argv))
        if not completed.ok:
            raise TreeError(
                "cannot list the tracked files: git exited with status "
                f"{completed.returncode}: {completed.stderr.strip()}"
            )
        return tuple(line for line in completed.stdout.splitlines() if line)

    def gitignored(self, paths: Sequence[str]) -> tuple[str, ...]:
        """Return ``paths`` without the ones git ignores, in the order given.

        Outside a work tree there is no ignore state to query, so every path
        passes through. No retry is needed for a pathspec beyond a symbolic link
        because every list this method filters comes from :meth:`files`, and the
        walk never yields a path inside a symbolic link.
        """
        if not paths:
            return ()
        if not self._in_work_tree():
            return tuple(paths)
        ignored: set[str] = set()
        for start in range(0, len(paths), _CHUNK):
            chunk = tuple(paths[start : start + _CHUNK])
            completed = self._git(
                ("git", "-C", str(self.root), "check-ignore", "--", *chunk)
            )
            if completed.returncode == 1:
                continue
            if not completed.ok:
                raise TreeError(
                    "cannot query the gitignore rules: git exited with status "
                    f"{completed.returncode}: {completed.stderr.strip()}"
                )
            ignored.update(line for line in completed.stdout.splitlines() if line)
        return tuple(path for path in paths if path not in ignored)

    def files(
        self,
        directories: Sequence[str],
        *,
        names: Sequence[str] = (),
        exclude: Sequence[str] = (),
        prune: Sequence[str] = (),
        prune_paths: Sequence[str] = (),
        entries: bool = False,
    ) -> tuple[str, ...]:
        """Return the files under ``directories``, in directory traversal order.

        ``names`` are basename patterns, empty meaning every file; ``exclude``
        are patterns matched against the whole relative path; ``prune`` are
        directory names that are never entered at any depth; ``prune_paths``
        are relative paths whose subtree is never entered. ``prune`` stops at
        every directory with that name at any depth, while ``prune_paths``
        matches only a directory the walk spells with that full relative path.
        A directory that does not exist contributes nothing, which is a fixture
        tree's normal state for the scans whose directory is optional.
        ``entries`` matches a name whatever the entry's type, so a symbolic
        link to a file is listed; the default keeps regular files only.
        """
        found: list[str] = []
        for directory in directories:
            base = self.root if directory == "." else self.root / directory
            if not base.is_dir():
                continue
            found.extend(
                _walk(
                    base,
                    directory,
                    names,
                    exclude,
                    frozenset(prune),
                    frozenset(prune_paths),
                    entries,
                )
            )
        return tuple(found)

    def text(self, path: str) -> str:
        """Return the text of ``path``, which is relative to the tree's root.

        Decoding replaces a byte that is not UTF-8 rather than stopping the scan:
        every pattern here is ASCII, so a replacement character cannot create a
        match.
        """
        try:
            return (self.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            raise TreeError(f"{path}: cannot be read: {error}") from error

    def lines(self, path: str) -> tuple[str, ...]:
        """Return the records of ``path`` as :func:`split_lines` splits them."""
        return split_lines(self.text(path))

    def _git(self, argv: tuple[str, ...]) -> Completed:
        """Run one git child with this tree's settings and return its result."""
        return stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_LABEL,
            cwd=self.root,
            env=self.environment,
            unset_env=tuple(
                name for name in os.environ if name not in self.environment
            ),
            timeout=self.timeout,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )

    def _in_work_tree(self) -> bool:
        """Return whether the root is inside a git work tree."""
        completed = self._git(
            ("git", "-C", str(self.root), "rev-parse", "--is-inside-work-tree")
        )
        return completed.ok and completed.stdout.strip() == "true"


def _walk(
    directory: Path,
    relative: str,
    names: Sequence[str],
    exclude: Sequence[str],
    prune: frozenset[str],
    prune_paths: frozenset[str],
    entries: bool,
) -> Iterator[str]:
    """Yield the files under ``directory`` in traversal order, as ``relative`` paths."""
    try:
        scanned = tuple(os.scandir(directory))
    except OSError as error:
        raise TreeError(f"{relative}: cannot be listed: {error}") from error
    for entry in scanned:
        path = f"{relative}/{entry.name}"
        try:
            if entry.is_dir(follow_symlinks=False):
                if entry.name in prune or path in prune_paths:
                    continue
                yield from _walk(
                    Path(entry.path),
                    path,
                    names,
                    exclude,
                    prune,
                    prune_paths,
                    entries,
                )
                continue
            if not entries and not entry.is_file(follow_symlinks=False):
                continue
        except OSError as error:
            raise TreeError(f"{path}: cannot be inspected: {error}") from error
        if names and not any(fnmatchcase(entry.name, name) for name in names):
            continue
        if any(fnmatchcase(path, pattern) for pattern in exclude):
            continue
        yield path

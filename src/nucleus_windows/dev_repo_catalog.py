"""The ``~/dev`` repository catalog: a symlink, or a clone with its submodules.

``Sync-DevRepoCatalog.ps1`` read each registry entry and, ``symlink`` winning over
``url``, either linked the target at an existing checkout or cloned the remote and
initialised its direct submodules.

Every failure soft-fails with a warning rather than stopping the apply: a dev
checkout is a convenience, and one unreachable remote must not abort the rest of
the host's configuration. The warnings are reported, never swallowed.
"""

import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output, process
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_windows import small

"""Public API of this module."""
__all__ = ("CatalogError", "Repository", "converge", "submodule_paths")

"""The command every reported line carries."""
_LABEL = "dev-repos"

"""The ``.gitmodules`` line that names one submodule's path."""
_SUBMODULE_PATH = re.compile(r"^\s*path\s*=\s*(\S+)\s*$")


class CatalogError(RuntimeError):
    """A repository entry is malformed, which the original skipped instead."""


@dataclass(frozen=True, slots=True)
class Repository:
    """One declared repository: where it belongs and how it gets there."""

    name: str
    """The entry's name, used only in reported lines."""

    target: Path
    """The absolute path the checkout lives at."""

    symlink: str | None = None
    """The path to link at ``target``, which wins over ``url``."""

    url: str | None = None
    """The remote to clone from when no symlink is declared."""


def submodule_paths(gitmodules: str) -> tuple[str, ...]:
    """Return the direct submodule paths a ``.gitmodules`` file names.

    A grouped path such as ``ext/foo`` is still a direct entry, so the file's own
    ordering is what decides: the root ``.gitmodules`` already enumerates them.
    """
    paths: list[str] = []
    for line in gitmodules.splitlines():
        match = _SUBMODULE_PATH.match(line)
        if match is not None:
            paths.append(match.group(1))
    return tuple(paths)


def converge(
    home: Path,
    repositories: Iterable[Mapping[str, JSON]],
    *,
    enabled: bool,
    effects: _Effects | None = None,
) -> None:
    """Provision every declared repository, warning rather than stopping.

    Raises:
        CatalogError: When a ``target`` escapes ``home``, because a registry typo
            would otherwise write outside the profile.
    """
    if not enabled:
        return
    applied = _default_effects() if effects is None else effects
    dev = home / "dev"
    dev.mkdir(parents=True, exist_ok=True)
    for entry in repositories:
        repository = _repository(home, entry)
        if repository is None:
            continue
        if repository.symlink is not None:
            _link(repository, applied)
        elif repository.url is not None:
            _clone(repository, applied)
        else:
            _report(
                Level.WARNING,
                f"repository {repository.name!r} has neither symlink nor url; skipping",
            )


def _repository(home: Path, entry: Mapping[str, JSON]) -> Repository | None:
    """Return one declared repository, or ``None`` when the entry is incomplete.

    Raises:
        CatalogError: When ``target`` is not below ``home``.
    """
    name = entry.get("name")
    target = entry.get("target")
    if (
        not isinstance(name, str)
        or not name
        or not isinstance(target, str)
        or not target
    ):
        _report(
            Level.WARNING, "repository entry is missing 'name' or 'target'; skipping"
        )
        return None
    resolved = _below(home, target)
    symlink = entry.get("symlink")
    url = entry.get("url")
    return Repository(
        name=name,
        target=resolved,
        symlink=symlink if isinstance(symlink, str) and symlink.strip() else None,
        url=url if isinstance(url, str) and url.strip() else None,
    )


def _below(home: Path, target: str) -> Path:
    """Return ``target`` as an absolute path that stays below ``home``.

    Raises:
        CatalogError: When the resolved path leaves ``home``.
    """
    candidate = Path(target)
    resolved = (candidate if candidate.is_absolute() else home / candidate).resolve()
    root = home.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise CatalogError(f"repository target {target!r} leaves the profile")
    return resolved


def _link(repository: Repository, effects: _Effects) -> None:
    """Create the symlink the entry declares, and protect it."""
    source = repository.symlink
    if source is None:
        return
    if effects.exists(repository.target):
        return
    repository.target.parent.mkdir(parents=True, exist_ok=True)
    try:
        effects.link(repository.target, Path(source))
    except OSError as error:
        raise CatalogError(
            f"failed to create symlink for {repository.name}: {error}"
        ) from error
    effects.set_protection(_LABEL, repository.target)


def _clone(repository: Repository, effects: _Effects) -> None:
    """Clone the remote, or verify and complete an existing checkout."""
    if (repository.target / ".git").is_dir():
        _verify_remote(repository, effects)
        _initialize_submodules(repository, effects)
        return
    if repository.target.exists() and any(repository.target.iterdir()):
        _report(
            Level.WARNING,
            f"{repository.target} exists but is not a git repo (soft fail)",
        )
        return
    repository.target.mkdir(parents=True, exist_ok=True)
    url = repository.url
    if url is None:
        return
    cloned = effects.git(("clone", url, str(repository.target)))
    if not cloned.ok:
        _report(
            Level.WARNING,
            f"failed to clone {repository.name} from {url} "
            f"(soft fail, exit {cloned.returncode}): {cloned.output}",
        )
        return
    _initialize_submodules(repository, effects)


def _verify_remote(repository: Repository, effects: _Effects) -> None:
    """Point ``origin`` at the declared remote when it differs."""
    current = effects.git(
        ("-C", str(repository.target), "config", "--get", "remote.origin.url")
    )
    if not current.ok or current.output == repository.url:
        return
    updated = effects.git(
        (
            "-C",
            str(repository.target),
            "remote",
            "set-url",
            "origin",
            repository.url or "",
        )
    )
    if not updated.ok:
        _report(
            Level.WARNING,
            f"failed to update remote for {repository.name} "
            f"(soft fail, exit {updated.returncode}): {updated.output}",
        )


def _initialize_submodules(repository: Repository, effects: _Effects) -> None:
    """Initialise each direct submodule that is not there yet."""
    gitmodules = repository.target / ".gitmodules"
    if not gitmodules.is_file():
        return
    for path in submodule_paths(gitmodules.read_text()):
        if (repository.target / path / ".git").is_dir():
            continue
        initialized = effects.git(
            ("-C", str(repository.target), "submodule", "update", "--init", path)
        )
        if not initialized.ok:
            _report(
                Level.WARNING,
                f"failed to initialize direct submodule {path} in {repository.name} "
                f"(soft fail, exit {initialized.returncode}): {initialized.output}",
            )


@dataclass(frozen=True, slots=True)
class _Result:
    """What one git invocation answered."""

    ok: bool
    """Whether the command exited zero."""

    returncode: int
    """The exit code, kept for the reported line."""

    output: str
    """The combined output, trimmed."""


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists."""

    git: Callable[[Sequence[str]], _Result]
    """Run one git command and answer its combined output."""

    link: Callable[[Path, Path], None]
    """Create the symlink at the first path pointing at the second."""

    set_protection: Callable[[str, Path], None]
    """Apply the delete protection after a managed link is created."""


def _default_effects() -> _Effects:
    """Return the effects bound to the real filesystem and to ``git``."""
    return _Effects(
        exists=lambda path: path.exists() or path.is_symlink(),
        git=_git,
        link=lambda target, source: target.symlink_to(source),
        set_protection=small.set_delete_protection,
    )


def _git(arguments: Sequence[str]) -> _Result:
    """Run one git command, keeping both streams so a diagnostic is never hidden."""
    completed = process.run(("git", *arguments), check=False)
    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    return _Result(
        ok=completed.ok, returncode=completed.returncode, output=combined.strip()
    )


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

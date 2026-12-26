"""Converging the ``~/dev`` checkouts a user's registry declares.

This module reads one repository entry and, ``symlink`` winning over ``url``,
either links the target at an existing checkout or clones the remote and
initialises its direct submodules. The ``submoduleDirectories`` pass runs after
the repositories.

Every failure soft-fails with a reported line rather than stopping the run: a dev
checkout is a convenience, and one unreachable remote must not abort the rest of
the host's configuration. The lines are reported, never swallowed, and the
counted total is the caller's last line.

WHY ``confine_to_home``: a Windows registry typo would otherwise write outside
the profile, so that host refuses a target that escapes it. The POSIX option
documents an absolute target as used as-is, so Home Manager does not confine.
"""

import os
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs, output, repo, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = (
    "CatalogError",
    "Effects",
    "GitResult",
    "Protection",
    "Repository",
    "converge",
    "report",
    "resolve_path",
    "run_git",
)

"""The command every reported line carries."""
_LABEL = "dev-repos"

"""The characters that make a declared directory path a shell-style pattern."""
_GLOB_CHARS = frozenset("*?[")


class CatalogError(RuntimeError):
    """A declared entry cannot be provisioned as written."""


@dataclass(frozen=True, slots=True)
class GitResult:
    """What one git invocation answered."""

    ok: bool
    """Whether the command exited zero."""

    returncode: int
    """The exit code, kept for the reported line."""

    output: str
    """The combined output, trimmed."""


@dataclass(frozen=True, slots=True)
class Protection:
    """The delete-protection pair a managed symlink is given and stripped of.

    Windows denies the delete permission with an ACL and POSIX sets ``uchg`` on
    Darwin, so the pair arrives from the host that owns the policy rather than
    being chosen here.
    """

    set: Callable[[str, Path], None]
    """Apply the protection, given this module's label and the link."""

    clear: Callable[[str, Path], None]
    """Clear the protection, given this module's label and the link."""


@dataclass(frozen=True, slots=True)
class Effects:
    """Every side effect the convergence needs, named once."""

    git: Callable[[Sequence[str]], GitResult]
    """Run one git command and answer its combined output."""

    link: Callable[[Path, Path], None]
    """Create the symlink at the first path pointing at the second."""

    remove: Callable[[Path], None]
    """Remove the file or symlink at the path."""


@dataclass(frozen=True, slots=True)
class Repository:
    """One declared repository: where it belongs and how it gets there."""

    name: str
    """The entry's name, used only in reported lines."""

    target: Path
    """The absolute path the checkout lives at."""

    symlink: Path | None = None
    """The path to link at ``target``, which wins over ``url``."""

    url: str | None = None
    """The remote to clone from when no symlink is declared."""


@dataclass(slots=True)
class _Failures:
    """The soft failures reported so far, which the caller warns about once."""

    count: int = 0
    """How many failures have been reported."""

    def report(self, message: str) -> None:
        """Report one soft failure and count it."""
        self.count += 1
        report(Level.WARNING, message)


def resolve_path(home: Path, declared: str) -> Path:
    """Return ``declared`` as a real path for the managed user.

    A relative path and ``~/...`` both live under ``home``. The tilde form is
    expanded here because the declaration is data: a quoted argument never
    expands one.
    """
    if declared == "~":
        return home
    if declared.startswith("~/"):
        return home / declared[2:]
    candidate = Path(declared)
    return candidate if candidate.is_absolute() else home / candidate


def converge(
    home: Path,
    repositories: Iterable[Mapping[str, JSON]],
    *,
    enabled: bool,
    submodule_directories: Iterable[Mapping[str, JSON]] = (),
    confine_to_home: bool = False,
    protection: Protection | None = None,
    effects: Effects | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> int:
    """Provision every declared repository and submodule directory below ``home``.

    Returns the number of non-fatal failures, each already reported, so the
    caller can close with one warning. Failing to create ``home/dev`` at all is
    not soft: nothing below it can then be provisioned.

    Raises:
        CatalogError: When ``confine_to_home`` is set and an entry names a path
            outside ``home``.
    """
    if not enabled:
        return 0
    applied = (
        _default_effects(report=report, stage=stage) if effects is None else effects
    )
    failures = _Failures()
    fs.ensure_dir(home / "dev")
    for entry in repositories:
        _repository(home, entry, applied, protection, failures, confine_to_home)
    for entry in submodule_directories:
        _submodule_directory(home, entry, applied, failures)
    return failures.count


def _repository(
    home: Path,
    entry: Mapping[str, JSON],
    effects: Effects,
    protection: Protection | None,
    failures: _Failures,
    confine_to_home: bool,
) -> None:
    """Provision one ``repositories`` entry."""
    name = _text(entry, "name")
    target = _text(entry, "target")
    if not name or not target:
        failures.report("repository entry is missing 'name' or 'target'; skipping")
        return
    resolved = resolve_path(home, target)
    if confine_to_home:
        _confine(home, target)
    if entry.get("symlinkFromRepoRoot") is True:
        root = _repo_root(name, failures)
        if root is not None:
            _link(Repository(name, resolved, root), effects, protection, failures)
        return
    declared = _text(entry, "symlink")
    if declared:
        if confine_to_home:
            _confine(home, declared)
        _link(
            Repository(name, resolved, resolve_path(home, declared)),
            effects,
            protection,
            failures,
        )
        return
    url = _text(entry, "url")
    if url:
        _clone(Repository(name, resolved, None, url), effects, failures)
        return
    failures.report(f"repository '{name}' has neither symlink nor url configured")


def _repo_root(name: str, failures: _Failures) -> Path | None:
    """Return the live checkout an entry links at, or ``None`` when it is unknown."""
    try:
        return repo.repository_root()
    except repo.RepositoryError as cause:
        failures.report(
            f"repository '{name}' has no repo-root symlink target ({cause})"
        )
        return None


def _confine(home: Path, declared: str) -> None:
    """Refuse a path that leaves ``home``.

    Raises:
        CatalogError: When the resolved path leaves ``home`` or names it.
    """
    resolved = resolve_path(home, declared).resolve()
    root = home.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise CatalogError(f"declared path {declared!r} leaves the profile")


def _link(
    repository: Repository,
    effects: Effects,
    protection: Protection | None,
    failures: _Failures,
) -> None:
    """Create the symlink the entry declares, replacing a stale one."""
    source = repository.symlink
    if source is None:
        return
    try:
        fs.ensure_dir(repository.target.parent)
    except OSError as error:
        failures.report(
            f"failed to create parent directory {repository.target.parent} "
            f"for {repository.name}: {error}"
        )
        return
    if repository.target.is_symlink():
        # WHY the resolve: Windows reports an absolute target in its extended-length
        # form, so comparing the stored target with the source never matches there
        # and every apply would rewrite a converged link.
        if repository.target.resolve() == source.resolve():
            return
        if protection is not None:
            protection.clear(_LABEL, repository.target)
        effects.remove(repository.target)
    elif repository.target.exists():
        failures.report(
            f"{repository.target} exists and is not a symlink for {repository.name}"
        )
        return
    try:
        effects.link(repository.target, source)
    except OSError as error:
        failures.report(f"failed to create symlink for {repository.name}: {error}")
        return
    if protection is not None:
        protection.set(_LABEL, repository.target)


def _clone(repository: Repository, effects: Effects, failures: _Failures) -> None:
    """Clone the remote, or verify and complete an existing checkout."""
    target = repository.target
    if (target / ".git").is_dir():
        _verify_remote(repository, effects, failures)
        _clone_directory_submodules(target, False, repository.name, effects, failures)
        return
    if target.exists() and not target.is_dir():
        failures.report(f"{target} exists and is not a directory")
        return
    if target.is_dir() and any(target.iterdir()):
        failures.report(f"{target} exists but is not a git repo")
        return
    url = repository.url
    if url is None:
        return
    try:
        fs.ensure_dir(target.parent)
    except OSError as error:
        failures.report(
            f"failed to create parent directory {target.parent} "
            f"for {repository.name}: {error}"
        )
        return
    cloned = effects.git(("clone", url, str(target)))
    if not cloned.ok:
        failures.report(
            f"failed to clone {repository.name} from {url} "
            f"(exit {cloned.returncode}): {cloned.output}"
        )
        return
    _clone_directory_submodules(target, False, repository.name, effects, failures)


def _verify_remote(
    repository: Repository, effects: Effects, failures: _Failures
) -> None:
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
        failures.report(
            f"failed to update remote for {repository.name} "
            f"(exit {updated.returncode}): {updated.output}"
        )


def _submodule_directory(
    home: Path,
    entry: Mapping[str, JSON],
    effects: Effects,
    failures: _Failures,
) -> None:
    """Provision one ``submoduleDirectories`` entry, expanding a pattern."""
    declared = _text(entry, "path")
    if not declared:
        failures.report("submodule directory entry is missing 'path'; skipping")
        return
    resolved = resolve_path(home, declared)
    recursive = entry.get("recursive") is True
    if _GLOB_CHARS & set(declared):
        base = resolved.parent
        if not base.is_dir():
            failures.report(
                f"base directory {base} does not exist for glob pattern '{declared}'"
            )
            return
        for match in sorted(base.glob(resolved.name)):
            _clone_directory_submodules(
                match, recursive, _label(match, home), effects, failures
            )
        return
    if not resolved.is_dir():
        failures.report(f"directory '{declared}' does not exist")
        return
    _clone_directory_submodules(resolved, recursive, declared, effects, failures)


def _label(path: Path, home: Path) -> str:
    """Return ``path`` as a reported line names it: relative to ``home``."""
    try:
        return path.relative_to(home).as_posix()
    except ValueError:
        return str(path)


def _clone_directory_submodules(
    directory: Path,
    recursive: bool,
    label: str,
    effects: Effects,
    failures: _Failures,
) -> None:
    """Initialise each direct submodule of ``directory`` that is not there yet."""
    if not (directory / ".gitmodules").is_file():
        return
    submodules = _submodules(directory, effects)
    if submodules is None:
        failures.report(f"failed to list submodules in {label}")
        return
    for name, path in submodules:
        if (directory / path / ".git").exists():
            continue
        arguments = ["-C", str(directory), "submodule", "update", "--init"]
        if recursive:
            arguments.append("--recursive")
        arguments.append(path)
        initialized = effects.git(tuple(arguments))
        if not initialized.ok:
            failures.report(
                f"failed to initialize submodule {path} in {label} "
                f"(exit {initialized.returncode}): {initialized.output}"
            )
            continue
        qualifier = " (recursive)" if recursive else ""
        report(None, f"initialized submodule {path}{qualifier} in {label}")
        _submodule_branch(directory, name, path, label, effects, failures)


def _submodules(
    directory: Path, effects: Effects
) -> tuple[tuple[str, str], ...] | None:
    """Return each direct submodule of ``directory`` as its name and path.

    A grouped path such as ``ext/foo`` is still a direct entry, so the file's
    own ordering decides: the root ``.gitmodules`` already enumerates them.
    ``None`` is a ``.gitmodules`` git could not read, which the caller reports
    rather than reading as a repository without submodules.
    """
    found = effects.git(
        (
            "-C",
            str(directory),
            "config",
            "--file",
            ".gitmodules",
            "--get-regexp",
            r"^submodule\..*\.path$",
        )
    )
    if not found.ok:
        return None
    return tuple(
        (
            key.removeprefix("submodule.").removesuffix(".path"),
            path,
        )
        for key, _, path in (line.partition(" ") for line in found.output.splitlines())
    )


def _submodule_branch(
    directory: Path,
    name: str,
    path: str,
    label: str,
    effects: Effects,
    failures: _Failures,
) -> None:
    """Leave a freshly initialised submodule on its branch rather than detached."""
    target = directory / path
    if not (target / ".git").exists():
        return
    current = effects.git(
        ("-C", str(target), "symbolic-ref", "--quiet", "--short", "HEAD")
    )
    if current.ok:
        report(
            None,
            f"submodule {path} already on branch '{current.output}' "
            f"after initialization in {label}",
        )
        return
    branch = _declared_branch(directory, name, target, effects)
    if branch is None:
        failures.report(
            f"could not resolve branch for freshly initialized submodule {path} "
            f"in {label} (leaving detached)"
        )
        return
    checked = effects.git(("-C", str(target), "checkout", branch))
    if checked.ok:
        report(
            None,
            f"checked out freshly initialized submodule {path} "
            f"on branch '{branch}' in {label}",
        )
        return
    created = effects.git(
        ("-C", str(target), "checkout", "-b", branch, "--track", f"origin/{branch}")
    )
    if created.ok:
        report(
            None,
            f"created+checked out branch '{branch}' for freshly initialized "
            f"submodule {path} in {label}",
        )
        return
    failures.report(
        f"failed to switch freshly initialized submodule {path} to branch "
        f"'{branch}' in {label} (exit {created.returncode}): {created.output}"
    )


def _declared_branch(
    directory: Path, name: str, target: Path, effects: Effects
) -> str | None:
    """Return the branch a submodule follows, or ``None`` when it follows nothing.

    ``submodule.<name>.branch`` is optional in ``.gitmodules``; its absence, and
    a literal ``.``, both mean "follow the remote's HEAD".
    """
    declared = effects.git(
        (
            "-C",
            str(directory),
            "config",
            "--file",
            ".gitmodules",
            "--get",
            f"submodule.{name}.branch",
        )
    )
    branch = declared.output if declared.ok else ""
    if branch and branch != ".":
        return branch
    head = effects.git(
        ("-C", str(target), "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    )
    if not head.ok:
        return None
    return head.output.removeprefix("origin/") or None


def report(level: Level | None, message: str) -> None:
    """Write one console line for ``message`` under this module's label."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def run_git(
    git: str,
    arguments: Sequence[str],
    env: Mapping[str, str] | None = None,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> GitResult:
    """Run one git command, streaming it live and keeping both streams."""
    completed = stream.run(
        (git, *arguments),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=env,
        unset_env=(
            () if env is None else tuple(name for name in os.environ if name not in env)
        ),
        check=False,
        report=report,
        stage=stage,
    )
    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    return GitResult(
        ok=completed.ok, returncode=completed.returncode, output=combined.strip()
    )


def _text(entry: Mapping[str, JSON], key: str) -> str:
    """Return ``entry``'s string value for ``key``, or the empty string."""
    value = entry.get(key)
    return value if isinstance(value, str) else ""


def _default_effects(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> Effects:
    """Return the effects bound to the real filesystem and to ``git``."""
    return Effects(
        git=lambda arguments: run_git("git", arguments, report=report, stage=stage),
        link=lambda target, source: target.symlink_to(
            source, target_is_directory=source.is_dir()
        ),
        remove=lambda path: path.unlink(),
    )

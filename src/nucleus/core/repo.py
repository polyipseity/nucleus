"""Finding the live nucleus checkout a command or a script must operate on.

An installed command ships a frozen store snapshot of ``src``, so a
``__file__``-relative root would reach the snapshot and a step fix would not
take effect until the next apply. Two owners resolve the checkout because two
kinds of caller differ: a command walks its own package ancestors, and a POSIX
script hands in the directory it runs from. Both read the caller's
``NUCLEUS_REPO_ROOT`` and the system file activation records first, and a
candidate that carries no ``src/flake.nix`` is not a checkout and is reported,
never silently replaced.
"""

import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

from nucleus.core import roots, stream
from nucleus.core.platform_ import current_host

"""Public API of this module."""
__all__ = (
    "REPO_ROOT_FILE_ENV",
    "RepositoryError",
    "is_checkout",
    "live_root",
    "repo_root_file",
    "repository_root",
    "script_repository_root",
)

"""The label every repo probe command line carries."""
_LABEL = "repo"

"""The environment variable that relocates the recorded system repo-root file."""
REPO_ROOT_FILE_ENV = "NUCLEUS_REPO_ROOT_SYSTEM_FILE"

"""The environment variable that names the checkout outright."""
_ROOT_ENV = "NUCLEUS_REPO_ROOT"

"""The file, under the SYSTEM root, that records the live checkout."""
_REPO_ROOT_FILE = "repo-root"

"""How far above a script the checkout may sit: ``src/nucleus_utils/shell/<file>``."""
_SCRIPT_DEPTHS = (1, 2, 3)

"""The root prefix a caller must never deploy or link into."""
_STORE_PREFIX = "/nix/store/"


class RepositoryError(Exception):
    """No live checkout could be determined or the named one is not a checkout."""


def is_checkout(path: Path) -> bool:
    """Return whether ``path`` holds the flake every command and step reads."""
    return (path / "src" / "flake.nix").is_file()


def repo_root_file() -> Path:
    """Return the system repo-root file.

    The ``NUCLEUS_REPO_ROOT_SYSTEM_FILE`` override picks a different file when
    it is set and non-empty.
    """
    override = os.environ.get(REPO_ROOT_FILE_ENV)
    if bool(override):
        return Path(override)
    return roots.defaults(current_host()).system / _REPO_ROOT_FILE


def live_root(hint: Path) -> Path:
    """Return the live checkout, ignoring a store snapshot ``hint``.

    WHY: a store snapshot is read-only, so a link or a merge into it would deploy
    content that never changes, and publishing it as ``NUCLEUS_REPO_ROOT`` would
    make every later resolver reach the snapshot silently. The hint is only
    published when it can be a checkout; the walk then answers.
    """
    # WHY as_posix: the store prefix is spelled with forward slashes, and
    # Windows turns a leading one into a backslash, which would publish a store
    # snapshot as the repository root on the host that has no Nix store.
    if str(hint) and not hint.as_posix().startswith(_STORE_PREFIX):
        os.environ[_ROOT_ENV] = str(hint)
    return repository_root()


def repository_root() -> Path:
    """Return the checkout the command operates on.

    ``NUCLEUS_REPO_ROOT`` wins, then the system file activation records, then
    the package's own ancestors. A root that names no checkout is reported
    rather than replaced.
    """
    override = os.environ.get(_ROOT_ENV)
    if bool(override):
        return _checkout(Path(override), f"NUCLEUS_REPO_ROOT '{override}'")
    recorded = _recorded_root(repo_root_file())
    if recorded is not None:
        return recorded
    # WHY parents[3]: this module sits at ``src/nucleus/core/``, so two parents stop
    # at ``src`` and report a checkout that was never resolved.
    root = Path(__file__).resolve().parents[3]
    if is_checkout(root):
        return root
    raise RepositoryError(
        "cannot determine the nucleus repository root; set NUCLEUS_REPO_ROOT to a "
        f"checkout (checked {repo_root_file()} and the package at {root})"
    )


def script_repository_root(
    script_dir: Path | None, *, warn: Callable[[str], None]
) -> Path:
    """Return the live checkout the POSIX script at ``script_dir`` belongs to.

    The order is: the caller's ``NUCLEUS_REPO_ROOT``, the system file activation
    records, up to three parents of ``script_dir``, then ``git rev-parse`` for the
    working directory.
    ``script_dir`` is optional because an activation body has no script of its
    own to hand in.

    WHY a store path is refused rather than returned: Nix evaluation can only
    ever yield a store snapshot, and accepting one silently would deploy
    symlinks into a read-only tree. ``warn`` receives the line that says so.
    """
    override = os.environ.get(_ROOT_ENV)
    if bool(override):
        candidate = Path(override)
        if _in_store(candidate):
            warn(
                f"NUCLEUS_REPO_ROOT points to Nix store path ({candidate}); "
                "ignoring it; use the system repo-root file instead"
            )
        else:
            return _checkout(candidate.resolve(), f"NUCLEUS_REPO_ROOT '{override}'")
    recorded = _script_recorded_root(repo_root_file(), warn=warn)
    if recorded is not None:
        return recorded
    for candidate in _script_ancestors(script_dir):
        if is_checkout(candidate):
            return candidate
    root = _git_root()
    if root is not None:
        return root
    raise RepositoryError(
        "cannot determine the nucleus repository root. Set NUCLEUS_REPO_ROOT or "
        "run from within the nucleus repo"
    )


def _recorded_root(path: Path) -> Path | None:
    """Return the checkout ``path`` records, or none when it records no checkout."""
    if not path.is_file():
        return None
    try:
        recorded = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise RepositoryError(f"cannot read {path}: {error}") from error
    if not recorded:
        raise RepositoryError(f"{path} records no repository root")
    candidate = Path(recorded)
    return candidate if is_checkout(candidate) else None


def _script_recorded_root(path: Path, *, warn: Callable[[str], None]) -> Path | None:
    """Return the checkout ``path`` records for a script, or none.

    WHY the system file at all: sudo and su reset the environment, and activation
    materializes ``<SYSTEM root>/repo-root``, so this is the one record every
    process on the host can read. A file that cannot be read, and a value that is
    neither absolute nor a checkout, count as absent, leaving the ancestor walk
    and git to resolve the checkout.
    """
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        # WHY: an unreadable record is an absent record here; the walk and git
        # still resolve the checkout, and a hard failure would break activation
        # for a file only root can read.
        return None
    recorded = lines[0].strip() if lines else ""
    if not recorded:
        return None
    candidate = Path(recorded)
    if _in_store(candidate):
        warn(
            f"system repo-root file points to Nix store path ({candidate}); "
            "ignoring it; run nucleus apply to re-materialize the live path"
        )
        return None
    if not candidate.is_absolute():
        return None
    return candidate if is_checkout(candidate) else None


def _script_ancestors(script_dir: Path | None) -> Iterator[Path]:
    """Yield the candidate checkouts above ``script_dir``, nearest first.

    WHY the physical path: a symlink chain such as ``/Users`` or an iCloud Drive
    mount breaks the climb, so every candidate is resolved before its flake is
    looked for. A ``script_dir`` that no longer exists yields nothing.
    """
    if script_dir is None:
        return
    try:
        base = script_dir.resolve(strict=True)
    except OSError:
        return
    for depth in _SCRIPT_DEPTHS:
        yield base.parents[depth - 1]


def _git_root() -> Path | None:
    """Return the checkout ``git`` names for the working directory, or none."""
    if shutil.which("git") is None:
        return None
    completed = stream.run(
        ("git", "rev-parse", "--show-toplevel"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    if not completed.ok:
        return None
    candidate = Path(completed.stdout.strip())
    return candidate if is_checkout(candidate) else None


def _in_store(path: Path) -> bool:
    """Return whether ``path`` names the Nix store."""
    return path.parts[:3] == ("/", "nix", "store")


def _checkout(path: Path, source: str) -> Path:
    """Return ``path`` as a checkout, or raise naming ``source``."""
    if not is_checkout(path):
        raise RepositoryError(f"{source} is not a nucleus checkout")
    return path

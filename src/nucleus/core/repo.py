"""Finding the live nucleus checkout a command must operate on.

An installed command ships a frozen store snapshot of ``src``, so a
``__file__``-relative root would reach the snapshot and a step fix would not
take effect until the next apply. The checkout is resolved in the order
``derive_repo_root`` in ``src/scripts/lib/lib.sh`` uses: the caller's
``NUCLEUS_REPO_ROOT``, the system file activation records, then the package's
own ancestors. A candidate that carries no ``src/flake.nix`` is not a checkout
and is reported, never silently replaced.
"""

import os
from pathlib import Path

from nucleus.core import roots
from nucleus.core.platform_ import current_host

"""Public API of this module."""
__all__ = (
    "REPO_ROOT_FILE_ENV",
    "RepositoryError",
    "is_checkout",
    "repo_root_file",
    "repository_root",
)

"""The environment variable that relocates the recorded system repo-root file."""
REPO_ROOT_FILE_ENV = "NUCLEUS_REPO_ROOT_SYSTEM_FILE"

"""The file, under the SYSTEM root, that records the live checkout."""
_REPO_ROOT_FILE = "repo-root"


class RepositoryError(Exception):
    """No live checkout could be determined or the named one is not a checkout."""


def is_checkout(path: Path) -> bool:
    """Return whether ``path`` holds the flake every command and step reads."""
    return (path / "src" / "flake.nix").is_file()


def repo_root_file() -> Path:
    """Return the system repo-root file, honouring the shell runner's override."""
    override = os.environ.get(REPO_ROOT_FILE_ENV)
    if override:
        return Path(override)
    return roots.defaults(current_host()).system / _REPO_ROOT_FILE


def repository_root() -> Path:
    """Return the checkout the command operates on.

    ``NUCLEUS_REPO_ROOT`` wins, then the system file activation records, then
    the package's own ancestors. A root that names no checkout is reported
    rather than replaced.
    """
    override = os.environ.get("NUCLEUS_REPO_ROOT")
    if override:
        return _checkout(Path(override), f"NUCLEUS_REPO_ROOT '{override}'")
    recorded = _recorded_root(repo_root_file())
    if recorded is not None:
        return recorded
    root = Path(__file__).resolve().parents[2]
    if is_checkout(root):
        return root
    raise RepositoryError(
        "cannot determine the nucleus repository root; set NUCLEUS_REPO_ROOT to a "
        f"checkout (checked {repo_root_file()} and the package at {root})"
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


def _checkout(path: Path, source: str) -> Path:
    """Return ``path`` as a checkout, or raise naming ``source``."""
    if not is_checkout(path):
        raise RepositoryError(f"{source} is not a nucleus checkout")
    return path

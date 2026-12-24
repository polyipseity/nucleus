"""Shared helpers for the NixOS activation steps.

Every step lives in its own module and exposes ``run(argv) -> int``. Nix calls
the package with ``python -m nucleus_nixos <module>``, so this file owns the
NixOS repo-root wrapper and the executable check; the shared process runner and
F1 output grammar come from ``nucleus.core.activation``.
"""

import os
from pathlib import Path

from nucleus.core import repo
from nucleus.core.activation import (
    ActivationError,
    entry,
    error,
    fail,
    notice,
    run,
    say,
    warn,
)

"""Public API of this module."""
__all__ = (
    "ActivationError",
    "entry",
    "error",
    "fail",
    "notice",
    "repo_environment",
    "repo_root",
    "require_executable",
    "run",
    "say",
    "warn",
)

"""The label the repo-root resolver reports under."""
_REPO_ROOT_LABEL = "repo-root"


def repo_environment(root: Path) -> dict[str, str]:
    """Return the environment with ``NUCLEUS_REPO_ROOT`` exported for a CLI."""
    return {**os.environ, "NUCLEUS_REPO_ROOT": str(root)}


def require_executable(label: str, value: str) -> str:
    """Return ``value`` when it names an executable file, else fail in one line.

    WHY up front: an absent or non-executable interpreter otherwise escapes
    ``subprocess.run`` as an ``OSError`` traceback instead of an F1 error line.
    """
    path = Path(value)
    if not path.is_file():
        fail(label, f"interpreter '{value}' is not a file.")
    if not os.access(path, os.X_OK):
        fail(label, f"interpreter '{value}' is not executable.")
    return value


def repo_root() -> Path | None:
    """Resolve the live nucleus checkout, or report why none was found.

    Resolution is delegated to ``nucleus.core.repo.script_repository_root``, so
    the activation steps share the single resolver, including its system
    repo-root file, ancestor walk, git fallback, Nix store refusal, and error
    messages.
    """
    try:
        return repo.script_repository_root(
            Path(__file__).resolve().parent,
            warn=lambda message: warn(_REPO_ROOT_LABEL, message),
        )
    except repo.RepositoryError as failure:
        error(_REPO_ROOT_LABEL, str(failure))
        return None

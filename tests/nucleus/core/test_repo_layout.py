"""Repository layout checks for the shared Nix plumbing and flake glue."""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests resolve layout paths under."""
_REPO = Path(__file__).resolve().parents[3]

"""Shared Nix files that live under ``src/nucleus`` after the move."""
_SHARED_PATHS = (
    "src/nucleus/home.nix",
    "src/nucleus/core/default.nix",
    "src/nucleus/config/python-env.nix",
    "src/nucleus/config/env-secrets.nix",
    "src/nucleus/config/script-tree.nix",
    "src/nucleus/environment/default.nix",
    "src/nucleus/posix/default.nix",
    "src/nucleus/users/registry.nix",
    "src/nucleus/users/overlay.nix",
)

"""Old shared paths that the move removes."""
_OLD_SHARED_PATHS = (
    "src/modules/home.nix",
    "src/modules/core.nix",
    "src/modules/lib/python-env.nix",
    "src/modules/lib/env-secrets.nix",
    "src/modules/lib/script-tree.nix",
    "src/modules/env/default.nix",
    "src/modules/posix/default.nix",
    "src/modules/lib/users-registry.nix",
    "src/modules/lib/users-overlay.nix",
)


def test_shared_nix_paths_live_under_nucleus() -> None:
    """Every shared Nix file exists at its nucleus path and not at its old path."""
    missing = [path for path in _SHARED_PATHS if not (_REPO / path).is_file()]
    stale = [path for path in _OLD_SHARED_PATHS if (_REPO / path).exists()]

    assert not missing, f"missing shared paths: {missing}"
    assert not stale, f"old shared paths still exist: {stale}"

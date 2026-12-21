"""Repository layout checks for the shared Nix plumbing, host/platform trees, and flake glue."""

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

"""Host and platform files that live under their domain packages."""
_HOST_PLATFORM_PATHS = (
    "src/nucleus_macos/host/default.nix",
    "src/nucleus_macos/platform/default.nix",
    "src/nucleus_macos/iterm2.nix",
    "src/nucleus_macos/apple-sdk-enhanced.nix",
    "src/nucleus_macos/apple-sdk-tools.nix",
    "src/nucleus_nixos/host/default.nix",
    "src/nucleus_nixos/platform/default.nix",
    "src/nucleus_windows/host/system/packages.dsc.yml",
    "src/nucleus_windows/host/user/env.dsc.yml",
    "src/nucleus_windows/platform/scripts/camilladsp-wasapi.cs",
)

"""Old host and platform roots removed by the move."""
_OLD_HOST_PLATFORM_PATHS = (
    "src/hosts",
    "src/platforms",
    "src/modules/iterm2.nix",
    "src/modules/lib/apple-sdk-enhanced.nix",
    "src/modules/lib/apple-sdk-tools.nix",
)


def test_shared_nix_paths_live_under_nucleus() -> None:
    """Every shared Nix file exists at its nucleus path and not at its old path."""
    missing = [path for path in _SHARED_PATHS if not (_REPO / path).is_file()]
    stale = [path for path in _OLD_SHARED_PATHS if (_REPO / path).exists()]

    assert not missing, f"missing shared paths: {missing}"
    assert not stale, f"old shared paths still exist: {stale}"


def test_host_and_platform_paths_live_under_domain_packages() -> None:
    """Host and platform files exist in their packages without old source roots."""
    missing = [path for path in _HOST_PLATFORM_PATHS if not (_REPO / path).is_file()]
    stale = [path for path in _OLD_HOST_PLATFORM_PATHS if (_REPO / path).exists()]

    assert not missing, f"missing host/platform paths: {missing}"
    assert not stale, f"old host/platform paths still exist: {stale}"

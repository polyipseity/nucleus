"""Repository layout checks for the shared Nix plumbing, host/platform trees, VM trees, and flake glue."""

from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests resolve layout paths under."""
_REPO = Path(__file__).resolve().parents[3]

"""Shared Nix files that live under ``src/nucleus``."""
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

"""Old shared paths."""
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

"""Old host and platform roots."""
_OLD_HOST_PLATFORM_PATHS = (
    "src/hosts",
    "src/platforms",
    "src/modules/iterm2.nix",
    "src/modules/lib/apple-sdk-enhanced.nix",
    "src/modules/lib/apple-sdk-tools.nix",
)

"""VM files that live under ``src/nucleus_vm``."""
_VM_PATHS = (
    "src/nucleus_vm/manifests/VMs.json",
    "src/nucleus_vm/manifests/VMs.schema.json",
    "src/nucleus_vm/manifests/vm-identity.nix",
    "src/nucleus_vm/manifests/vm-descriptor.schema.json",
    "src/nucleus_vm/manifests/vm-guest-ssh-public-key-paths.json",
    "src/nucleus_vm/manifests/nixos-domain.xml",
    "src/nucleus_vm/manifests/utm-config.plist.xml",
    "src/nucleus_vm/templates/README.md",
    "src/nucleus_vm/NixOS/base-guest.nix",
    "src/nucleus_vm/Windows/packer.pkr.hcl",
    "src/nucleus_vm/macOS/packer.pkr.hcl",
    "src/nucleus_vm/guests/NixOS/guest.nix",
    "src/nucleus_vm/vagrant.nix",
    "src/nucleus_vm/vagrant-plugins.nix",
    "src/nucleus_vm/patches/vagrant-utm-gemspec.patch",
)

"""Old VM roots and moved module files."""
_OLD_VM_PATHS = (
    "src/vms",
    "src/modules/vms",
    "src/modules/vagrant.nix",
    "src/modules/lib/vagrant-plugins.nix",
    "src/modules/lib/vagrant-utm-gemspec.patch",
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


def test_vm_paths_live_under_nucleus_vm() -> None:
    """VM files exist under ``src/nucleus_vm`` without the old source roots."""
    missing = [path for path in _VM_PATHS if not (_REPO / path).is_file()]
    stale = [path for path in _OLD_VM_PATHS if (_REPO / path).exists()]

    assert not missing, f"missing VM paths: {missing}"
    assert not stale, f"old VM paths still exist: {stale}"

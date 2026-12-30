"""Repository layout checks for shared Nix plumbing, host/platform trees, VM trees, script payloads, owning-package modules, and flake glue."""

import os
from pathlib import Path

"""Public API of this test module (empty)."""
__all__ = ()

"""The repository root these tests resolve layout paths under."""
_REPO_ROOT = Path(__file__).resolve().parents[1]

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


"""Moved script payload files that live inside their owning packages."""
_SCRIPT_PAYLOAD_PATHS = (
    "src/nucleus/core/merge_harness_models.py",
    "src/nucleus_check/instruction_byte_cap.py",
    "src/nucleus_ai/litellm_aliases.py",
    "src/nucleus_macos/wallpaper_store.py",
    "src/nucleus_utils/trust_pi.py",
    "src/nucleus_utils/trust_vscode.py",
    "src/nucleus_utils/configs/neovim/init.lua",
    "src/nucleus_utils/configs/trust-paths.json",
    "src/nucleus_utils/configs/trust-paths.schema.json",
    "src/nucleus_utils/shell/bash-guard.sh",
    "src/nucleus_utils/shell/pwsh-guard.ps1",
    "src/nucleus_utils/shell/python-handover.ps1",
    "src/nucleus_utils/shell/safe-delete-shim.sh",
    "src/nucleus_utils/shell/init.zsh",
    "src/nucleus_utils/shell/profile.ps1.in",
    "src/nucleus_utils/harness/filters/safe-delete.ts",
    "src/nucleus_utils/harness/decision-contract.schema.json",
    "src/nucleus_vm/Android/payloads/fake-wifi-boot.sh",
    "src/nucleus_vm/Android/payloads/fake-wifi-revert.sh",
    "src/nucleus_vm/Android/payloads/root-props.sh",
)

"""Every module, config, package, completion, and registry path moved into its owning package."""
_MODULE_DESTINATION_PATHS = (
    "src/nucleus/config/https-proxy.nix",
    "src/nucleus/config/secrets.nix",
    "src/nucleus/config/symlinks.nix",
    "src/nucleus/config/git/MacBook.gitconfig",
    "src/nucleus/config/git/NixOS.gitconfig",
    "src/nucleus/config/git/Windows.gitconfig",
    "src/nucleus/config/nix/nix.custom.MacBook.conf",
    "src/nucleus/config/ssh/linux-builder-known_hosts",
    "src/nucleus/config/ssh/ssh_config.d/100-linux-builder.conf",
    "src/nucleus/config/ssh/sshd_config.d/50-nucleus.conf",
    "src/nucleus_ai/ai.nix",
    "src/nucleus_ai/deepfilternet.nix",
    "src/nucleus_ai/qmd.nix",
    "src/nucleus_ai/voice-transcription.nix",
    "src/nucleus_ai/configs/litellm/cline_handler.py",
    "src/nucleus_ai/configs/litellm/config.yml",
    "src/nucleus_ai/configs/litellm/logging_config.json",
    "src/nucleus_ai/configs/litellm/logging_formatter.py",
    "src/nucleus_ai/configs/ollama/models.json",
    "src/nucleus_ai/configs/ollama/models.schema.json",
    "src/nucleus_cloud/cloud-drives.nix",
    "src/nucleus_cloud/mount-identity.nix",
    "src/nucleus_gc/gc-activations.nix",
    "src/nucleus_gc/gc-options.nix",
    "src/nucleus_integrations/apps.json",
    "src/nucleus_integrations/apps.schema.json",
    "src/nucleus_packages/desired.json",
    "src/nucleus_packages/desired.schema.json",
    "src/nucleus_packages/litellm-1.109.nix",
    "src/nucleus_packages/model-cost-map-retry-wait-for-import.patch",
    "src/nucleus_packages/nixpkgs-overrides.nix",
    "src/nucleus_packages/r.nix",
    "src/nucleus_packages/scoop-manifests/deep-filter.json",
    "src/nucleus_packages/scoop-manifests/glaxnimate.json",
    "src/nucleus_packages/scoop-manifests/inter.json",
    "src/nucleus_packages/scoop-manifests/rip2.json",
    "src/nucleus_packages/scoop-manifests/sigrok-cli.json",
    "src/nucleus_packages/scoop-manifests/source-serif.json",
    "src/nucleus_check/completions/nucleus-apps.json",
    "src/nucleus_check/completions/nucleus-apps.schema.json",
    "src/nucleus_check/completions/nucleus-cli-spec.json",
    "src/nucleus_check/completions/nucleus-cli-spec.schema.json",
    "src/nucleus_check/completions/zsh/_nucleus",
    "src/nucleus_check/release-ages.json",
    "src/nucleus_check/release-ages.schema.json",
    "src/nucleus_check/dummy-keys.json",
    "src/nucleus_check/dummy-keys.schema.json",
    "src/nucleus_svc/camillagui-backend.nix",
    "src/nucleus_svc/postgres.nix",
    "src/nucleus_svc/redis.nix",
    "src/nucleus_svc/service-commands.nix",
    "src/nucleus_svc/services.json",
    "src/nucleus_svc/services.schema.json",
    "src/nucleus_svc/logging-paths.nix",
    "src/nucleus_svc/services-json-path.nix",
    "src/nucleus_svc/configs/asound/asound.conf",
    "src/nucleus_svc/configs/camilladsp/MacBook/2-band automatic gain control (-14 LUFS).yml",
    "src/nucleus_svc/configs/camilladsp/MacBook/config.yml",
    "src/nucleus_svc/configs/camilladsp/MacBook/default.yml",
    "src/nucleus_svc/configs/camilladsp/NixOS/2-band automatic gain control (-14 LUFS).yml",
    "src/nucleus_svc/configs/camilladsp/NixOS/config.yml",
    "src/nucleus_svc/configs/camilladsp/NixOS/default.yml",
    "src/nucleus_svc/configs/camilladsp/Windows/2-band automatic gain control (-14 LUFS).yml",
    "src/nucleus_svc/configs/camilladsp/Windows/config.yml",
    "src/nucleus_svc/configs/camilladsp/Windows/default.yml",
    "src/nucleus_svc/configs/camillagui-backend/config-MacBook.yml",
    "src/nucleus_svc/configs/camillagui-backend/config-NixOS.yml",
    "src/nucleus_svc/configs/camillagui-backend/config-Windows.yml",
    "src/nucleus_utils/agents.nix",
    "src/nucleus_utils/cursor.nix",
    "src/nucleus_utils/dev-repos.nix",
    "src/nucleus_utils/editors.nix",
    "src/nucleus_utils/ext-discord-music-rpc.nix",
    "src/nucleus_utils/fonts.nix",
    "src/nucleus_utils/git.nix",
    "src/nucleus_utils/hermes-agent.nix",
    "src/nucleus_utils/pwsh.nix",
    "src/nucleus_utils/wallpapers.nix",
    "src/nucleus_utils/shell/agent-env-vars.nix",
    "src/nucleus_utils/shell/aliases.nix",
    "src/nucleus_utils/shell/default.nix",
    "src/nucleus_utils/shell/starship.nix",
    "src/nucleus_utils/hermes-secrets.nix",
    "src/nucleus_utils/strip-metadata-types.nix",
    "src/nucleus_utils/wallpaper-paths.nix",
    "src/nucleus_utils/configs/harness-capabilities.json",
    "src/nucleus_utils/configs/harness-capabilities.schema.json",
    "src/nucleus_utils/configs/harness-filters.json",
    "src/nucleus_utils/configs/harness-filters.schema.json",
    "src/nucleus_utils/configs/harness-models.json",
    "src/nucleus_utils/configs/harness-models.schema.json",
    "src/nucleus_utils/configs/hermes-skills.json",
    "src/nucleus_utils/configs/hermes-skills.schema.json",
    "src/nucleus_utils/configs/libreoffice/default.nix",
    "src/nucleus_utils/configs/libreoffice/libreoffice.schema.json",
    "src/nucleus_utils/configs/qtpass/default.nix",
    "src/nucleus_vm/vagrant.nix",
    "src/nucleus_vm/vagrant-plugins.nix",
    "src/nucleus_vm/patches/vagrant-utm-gemspec.patch",
)

"""The deleted script tree, composed so this test does not name it literally."""
_DELETED_SCRIPTS = "src/" + "scripts"

"""The deleted modules tree, composed so this test does not name it literally."""
_DELETED_MODULES = "src/" + "modules"

"""The other deleted source roots, composed so this test does not name them literally."""
_DELETED_TREES = (
    _DELETED_MODULES,
    "src/" + "hosts",
    "src/" + "platforms",
    "src/" + "vms",
)

"""Historical files that may still name the deleted tree.

The root ``.gitignore`` carries an unremovable exception line for a deleted
ignored directory and is never edited.
"""
_HISTORICAL_SCRIPTS_REFERENCES = frozenset({".gitignore"})

"""Historical files that may name a deleted source tree.

The root ``.gitignore`` carries unremovable exception lines for deleted ignored
directories, and this test names the old paths as expected-negative constants.
"""
_HISTORICAL_TREE_REFERENCES = frozenset({".gitignore", "tests/test_repo_layout.py"})

"""Directories the deleted-tree text scan never enters."""
_SCAN_SKIPPED_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pi",
        ".pytest_cache",
        ".ruff_cache",
        ".rumdl_cache",
        ".superpowers",
        ".venv",
        "__pycache__",
    }
)


def test_shared_nix_paths_live_under_nucleus() -> None:
    """Every shared Nix file exists at its nucleus path and not at its old path."""
    missing = [path for path in _SHARED_PATHS if not (_REPO_ROOT / path).is_file()]
    stale = [path for path in _OLD_SHARED_PATHS if (_REPO_ROOT / path).exists()]

    assert not missing, f"missing shared paths: {missing}"
    assert not stale, f"old shared paths still exist: {stale}"


def test_host_and_platform_paths_live_under_domain_packages() -> None:
    """Host and platform files exist in their packages without old source roots."""
    missing = [
        path for path in _HOST_PLATFORM_PATHS if not (_REPO_ROOT / path).is_file()
    ]
    stale = [path for path in _OLD_HOST_PLATFORM_PATHS if (_REPO_ROOT / path).exists()]

    assert not missing, f"missing host/platform paths: {missing}"
    assert not stale, f"old host/platform paths still exist: {stale}"


def test_vm_paths_live_under_nucleus_vm() -> None:
    """VM files exist under ``src/nucleus_vm`` without the old source roots."""
    missing = [path for path in _VM_PATHS if not (_REPO_ROOT / path).is_file()]
    stale = [path for path in _OLD_VM_PATHS if (_REPO_ROOT / path).exists()]

    assert not missing, f"missing VM paths: {missing}"
    assert not stale, f"old VM paths still exist: {stale}"


def test_remaining_modules_live_under_owning_packages() -> None:
    """Every moved module, config, package, and registry exists and the old tree is gone."""
    missing = [
        path for path in _MODULE_DESTINATION_PATHS if not (_REPO_ROOT / path).is_file()
    ]

    assert not missing, f"missing module destination paths: {missing}"
    assert not (_REPO_ROOT / _DELETED_MODULES).exists(), (
        "the deleted modules tree still exists"
    )


def test_script_payload_lives_under_owning_packages() -> None:
    """Every converted or moved script payload exists at its package path."""
    missing = [
        path for path in _SCRIPT_PAYLOAD_PATHS if not (_REPO_ROOT / path).is_file()
    ]
    stale = (_REPO_ROOT / _DELETED_SCRIPTS).exists()

    assert not missing, f"missing script payload paths: {missing}"
    assert not stale, "the deleted script tree still exists"


def _tree_offenders(tree: str, allowlist: frozenset[str]) -> tuple[str, ...]:
    """Return repository files that name ``tree``, in path order."""
    token = tree.encode()
    windows_token = tree.replace("/", "\\").encode()
    offenders: list[str] = []
    for current, directories, files in os.walk(_REPO_ROOT):
        directories[:] = sorted(
            name for name in directories if name not in _SCAN_SKIPPED_DIRS
        )
        for name in sorted(files):
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(_REPO_ROOT).as_posix()
            if relative in allowlist:
                continue
            data = path.read_bytes()
            if token in data or windows_token in data:
                offenders.append(relative)
    return tuple(sorted(offenders))


def test_no_repository_file_names_the_deleted_script_tree() -> None:
    """No repository file references the deleted script tree except the .gitignore line."""
    offenders = _tree_offenders(_DELETED_SCRIPTS, _HISTORICAL_SCRIPTS_REFERENCES)
    assert offenders == (), "files still name the deleted script tree: " + ", ".join(
        offenders
    )


def test_no_repository_file_names_an_old_source_tree() -> None:
    """No repository file references a deleted source tree except the allowlist."""
    offenders = {
        tree: _tree_offenders(tree, _HISTORICAL_TREE_REFERENCES)
        for tree in _DELETED_TREES
    }
    named = {tree: paths for tree, paths in offenders.items() if paths}
    assert not named, "files still name deleted source trees: " + "; ".join(
        f"{tree}: {', '.join(paths)}" for tree, paths in sorted(named.items())
    )


def test_every_camilladsp_config_is_listed() -> None:
    """Every file under the camilladsp config tree is in the destination list."""
    root = _REPO_ROOT / "src/nucleus_svc/configs/camilladsp"
    actual = {
        path.relative_to(_REPO_ROOT).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    }
    listed = {
        path
        for path in _MODULE_DESTINATION_PATHS
        if path.startswith("src/nucleus_svc/configs/camilladsp/")
    }
    assert actual == listed, (
        f"camilladsp config coverage differs: unlisted={sorted(actual - listed)} "
        f"absent={sorted(listed - actual)}"
    )

"""Resolving per-user overlay config sources on every host.

The Windows ``Resolve-*`` and ``Get-*`` helpers and the POSIX shell resolver
``src/scripts/lib/resolve-user-config.sh`` both answered which file in
``src/users/`` a config deploys from; this module is that answer for both hosts,
so the deployment helpers stay about deployment. The shell resolver passed a
live checkout root because a Nix store snapshot would deploy links into a
read-only tree; a caller here passes the same validated root.

Two contracts from that module's header hold here. Deployment priority is the
order of ``.agents/instructions/app-config-policy.instructions.md``, and a
resolver only names the source that the highest-priority method deploys.
Deduplication of entry names is case-insensitive, the weakest constraint that
works on NTFS, POSIX, and Nix, so two entries differing only in case are one
entry.
"""

import re
from pathlib import Path

"""Public API of this module."""
__all__ = (
    "ConfigResolveError",
    "is_wallpaper_image_name",
    "resolve_user_config_file",
    "resolve_user_config_first_level_entry",
    "resolve_user_config_source",
    "resolve_wallpaper_encrypted_blob",
    "resolve_wallpaper_unencrypted_file",
    "user_config_first_level_entry_list",
    "wallpaper_encrypted_blob_list",
    "wallpaper_unencrypted_file_list",
)

"""The overlay directory every per-user source lives under."""
_USERS = Path("src") / "users"

"""The overlay every per-user directory falls back to."""
_DEFAULT_USER = "default"

"""The overlay config directory the wallpapers live under."""
_WALLPAPERS = "wallpapers"

"""The wallpaper overlay entry holding SOPS-encrypted blobs."""
_ENCRYPTED = "encrypted"

"""The wallpaper overlay entry holding plain images."""
_PLAIN = "wallpapers"

"""The extension every encrypted wallpaper blob ends with, compared case-insensitively."""
_BLOB_SUFFIX = ".sops"

"""The image names a plain wallpaper may carry, as case-insensitive regex."""
_IMAGE_NAME = re.compile(r"\.(gif|jpe?g|png|webp)$", re.IGNORECASE)


class ConfigResolveError(Exception):
    """An overlay source or first-level entry that does not exist."""


def resolve_user_config_source(
    user: str,
    config_name: str,
    extension: str,
    host_name: str,
    repo_root: Path,
) -> Path:
    """Return the host-specific overlay file for ``user``'s ``config_name``.

    The per-user file wins over the ``default`` one; neither existing is an
    error rather than a silent fallback.
    """
    relative = Path(config_name) / f"{host_name}.{extension}"
    per_user = repo_root / _USERS / user / relative
    default = repo_root / _USERS / _DEFAULT_USER / relative
    if per_user.is_file():
        return per_user
    if default.is_file():
        return default
    raise ConfigResolveError(
        "Resolve-UserConfigSource: no source found for user "
        f"'{user}', config '{config_name}', extension '{extension}' "
        f"(tried '{per_user}' and '{default}')"
    )


def resolve_user_config_file(
    user: str,
    config_name: str,
    relative_path: str,
    repo_root: Path,
) -> Path:
    """Return the non-host-specific overlay file ``relative_path`` names.

    Only the first path segment is overlay-merged: it selects a file or a
    directory from the per-user directory or the ``default`` one, and the
    remaining segments resolve inside the selected entry without further merging.
    """
    per_user_root = repo_root / _USERS / user / config_name
    default_root = repo_root / _USERS / _DEFAULT_USER / config_name
    segments = [
        segment for segment in relative_path.replace("\\", "/").split("/") if segment
    ]
    first_segment = segments[0] if segments else relative_path
    rest_path = "/".join(segments[1:])
    per_user_entry = per_user_root / first_segment
    default_entry = default_root / first_segment
    if per_user_entry.exists():
        entry_root = per_user_entry
    elif default_entry.exists():
        entry_root = default_entry
    else:
        raise ConfigResolveError(
            "Resolve-UserConfigFile: no first-level entry for user "
            f"'{user}', config '{config_name}', relative path '{relative_path}' "
            f"(tried '{per_user_entry}' and '{default_entry}')"
        )
    resolved = entry_root / rest_path if rest_path else entry_root
    if resolved.exists():
        return resolved
    raise ConfigResolveError(
        "Resolve-UserConfigFile: no source found for user "
        f"'{user}', config '{config_name}', relative path '{relative_path}' "
        f"(resolved '{resolved}')"
    )


def resolve_user_config_first_level_entry(
    user: str,
    config_name: str,
    entry_name: str,
    repo_root: Path,
) -> Path:
    """Return the per-user, else ``default``, first-level entry ``entry_name``."""
    per_user = repo_root / _USERS / user / config_name / entry_name
    default = repo_root / _USERS / _DEFAULT_USER / config_name / entry_name
    if per_user.exists():
        return per_user
    if default.exists():
        return default
    raise ConfigResolveError(
        "Resolve-UserConfigFirstLevelEntry: no source found for user "
        f"'{user}', config '{config_name}', entry '{entry_name}' "
        f"(tried '{per_user}' and '{default}')"
    )


def user_config_first_level_entry_list(
    user: str,
    config_name: str,
    repo_root: Path,
) -> tuple[str, ...]:
    """Return the first-level entry names of ``user``'s ``config_name`` directory.

    Names are deduplicated case-insensitively across the per-user and ``default``
    directories, so ``Desktop.ini`` and ``desktop.ini`` count as one entry.
    """
    per_user = repo_root / _USERS / user / config_name
    default = repo_root / _USERS / _DEFAULT_USER / config_name
    names: dict[str, str] = {}
    for root in (per_user, default):
        if not root.is_dir():
            continue
        for child in root.iterdir():
            names.setdefault(child.name.casefold(), child.name)
    return tuple(names.values())


def is_wallpaper_image_name(file_name: str) -> bool:
    """Return whether ``file_name`` carries one of the wallpaper image extensions."""
    return _IMAGE_NAME.search(file_name) is not None


def wallpaper_encrypted_blob_list(user: str, repo_root: Path) -> tuple[str, ...]:
    """Return the sorted ``*.sops`` blob names under ``user``'s encrypted entry."""
    encrypted_dir = resolve_user_config_first_level_entry(
        user, _WALLPAPERS, _ENCRYPTED, repo_root
    )
    return tuple(
        sorted(
            child.name
            for child in encrypted_dir.iterdir()
            if child.is_file() and child.name.casefold().endswith(_BLOB_SUFFIX)
        )
    )


def wallpaper_unencrypted_file_list(user: str, repo_root: Path) -> tuple[str, ...]:
    """Return the sorted image names under ``user``'s plain wallpapers entry."""
    wallpapers_dir = resolve_user_config_first_level_entry(
        user, _WALLPAPERS, _PLAIN, repo_root
    )
    return tuple(
        sorted(
            child.name
            for child in wallpapers_dir.iterdir()
            if child.is_file() and is_wallpaper_image_name(child.name)
        )
    )


def resolve_wallpaper_encrypted_blob(
    user: str, blob_name: str, repo_root: Path
) -> Path:
    """Return the encrypted wallpaper blob ``blob_name`` of ``user``."""
    return resolve_user_config_file(
        user, _WALLPAPERS, f"{_ENCRYPTED}/{blob_name}", repo_root
    )


def resolve_wallpaper_unencrypted_file(
    user: str, file_name: str, repo_root: Path
) -> Path:
    """Return the plain wallpaper file ``file_name`` of ``user``."""
    return resolve_user_config_file(
        user, _WALLPAPERS, f"{_PLAIN}/{file_name}", repo_root
    )

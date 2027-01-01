"""Removing decrypted wallpapers whose managed source is gone.

The wallpapers directory holds decrypted copies of the managed assets. An entry
whose source disappeared from the repo, or whose user overlay no longer names
it, is a leftover the activation will never refresh, so this step drops it.
"""

from pathlib import Path

from nucleus_gc import console, context, deletion

"""Public API of this module."""
__all__ = ("stale",)

"""The overlay directory the managed wallpaper sources live under."""
_CONFIG = "wallpapers"

"""The per-user directory of decrypted wallpapers."""
_DECRYPTED = "wallpapers"

"""The per-user directory of encrypted blobs."""
_ENCRYPTED = "encrypted"


def stale(root: Path) -> int:
    """Remove every decrypted wallpaper whose managed source no longer exists.

    Returns how many removals failed, zero when every stale wallpaper went.
    """
    output_dir = Path.home() / "Pictures" / "wallpapers"
    if not output_dir.is_dir():
        return 0
    user = context.login_name()
    failures = 0
    for candidate in output_dir.iterdir():
        if candidate.name.startswith(".") or candidate.suffix == ".xml":
            continue
        if candidate.is_symlink():
            if not _resolves(root, user, _DECRYPTED, candidate.name) and not (
                deletion.remove(candidate)
            ):
                console.error_line(
                    f"failed to remove stale wallpaper symlink '{candidate}'"
                )
                failures += 1
            continue
        if not candidate.is_file():
            continue
        if _resolves(root, user, _ENCRYPTED, f"{candidate.name}.sops"):
            continue
        if not deletion.remove(candidate):
            console.error_line(f"failed to remove stale wallpaper '{candidate}'")
            failures += 1
    return failures


def _resolves(root: Path, user: str, directory: str, name: str) -> bool:
    """Return whether the user overlay or the default overlay names ``name``.

    WHY the resolution is silent: a missing source is the expected case here, so
    no warning is reported.
    """
    for owner in (user, "default"):
        base = root / "src" / "users" / owner / _CONFIG / directory
        if (base / name).exists():
            return True
    return False

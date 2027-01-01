"""Sync the macOS lock-screen wallpaper with the desktop wallpaper.

macOS keeps two independent wallpaper surfaces for every Space and every
display in ``~/Library/Application Support/com.apple.wallpaper/Store/Index.plist``:
``Desktop`` (the picture on the desktop) and ``Idle`` (the picture shown on the
lock screen and by the screen saver).  Setting a desktop picture -- everything
``desktoppr`` does -- only writes ``Desktop``, so ``Idle`` keeps whatever macOS
was configured with and the lock screen drifts away from the desktop.

This module rewrites ``Desktop`` and ``Idle`` for every Space and display to the
same folder choice.  The choice is copied from an existing folder choice in the
store and only its URL is repointed, so Apple's exact ``Configuration`` and
``EncodedOptionValues`` shapes (placement, colour, shuffle frequency) survive.

The rewrite is idempotent (a converged store is left untouched), atomic (write
to a sibling temp file, then rename), and keeps one backup of the previous
store. It exits non-zero when the store holds no folder choice to copy (the
caller must then set the folder wallpaper once through System Settings), and
exits 3 when macOS refuses write access to the store.

CLI: python -m nucleus_macos.wallpaper_store <store-plist> <wallpaper-folder>
"""

import datetime
import errno
import os
import plistlib
import shutil
import sys
from collections.abc import Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, NoReturn, cast

"""Public API of this module."""
__all__ = (
    "StoreNotWritable",
    "WallpaperStoreError",
    "choice_config",
    "choice_url",
    "converge",
    "converged_surface",
    "find_template",
    "first_choice",
    "folder_uris",
    "is_converged",
    "is_folder_choice",
    "main",
    "surface_last_set",
    "walk_surfaces",
    "write_atomically",
)

"""Wallpaper provider identifier for image choices."""
_IMAGE_PROVIDER = "com.apple.wallpaper.choice.image"
"""Configuration type marking a folder-backed wallpaper choice."""
_FOLDER_TYPE = "imageFolder"
"""Wallpaper surface keys synced between desktop and lock screen."""
_SURFACE_KEYS = ("Desktop", "Idle")
# macOS can refuse the write outright: the wallpaper store sits under
# ~/Library/Application Support, which is off limits to some processes.
"""Errno values macOS uses to refuse writing the store."""
_REFUSAL_ERRNOS = (errno.EACCES, errno.EPERM, errno.EROFS)
"""Exit code reported when macOS refuses write access."""
_EXIT_REFUSED = 3


class StoreNotWritable(Exception):
    """macOS refused to let this process write the wallpaper store."""


class WallpaperStoreError(Exception):
    """The wallpaper store cannot be converged from its current contents."""


def _fail(message: str) -> NoReturn:
    """Raise a diagnostic failure for the caller to print and report."""
    raise WallpaperStoreError(message)


def first_choice(surface: object) -> dict[str, Any] | None:
    """Return the first choice of a wallpaper surface, or None."""
    if not isinstance(surface, Mapping):
        return None
    content = cast("Mapping[str, Any]", surface).get("Content")
    if not isinstance(content, Mapping):
        return None
    choices = cast("Mapping[str, Any]", content).get("Choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    return first if isinstance(first, dict) else None


def choice_config(choice: object) -> dict[str, Any] | None:
    """Decode the nested Configuration blob of a choice, or None if unreadable."""
    if not isinstance(choice, Mapping):
        return None
    blob = cast("Mapping[str, Any]", choice).get("Configuration")
    if not isinstance(blob, bytes):
        return None
    try:
        config = plistlib.loads(blob)
    except plistlib.InvalidFileException, ValueError:
        return None
    return config if isinstance(config, dict) else None


def is_folder_choice(choice: object) -> bool:
    """Whether the choice holds a folder-backed wallpaper configuration."""
    config = choice_config(choice)
    return bool(config is not None and config.get("type") == _FOLDER_TYPE)


def choice_url(choice: object) -> str | None:
    """Return the folder URL recorded by a wallpaper choice."""
    config = choice_config(choice)
    if config is None:
        return None
    url = config.get("url")
    if not isinstance(url, Mapping):
        return None
    relative = cast("Mapping[str, Any]", url).get("relative")
    return relative if isinstance(relative, str) else None


def walk_surfaces(node: object, found: list[dict[str, Any]]) -> None:
    """Collect every node holding a Desktop or Idle surface."""
    if not isinstance(node, dict):
        return
    mapping = cast("dict[str, Any]", node)
    if any(key in mapping for key in _SURFACE_KEYS):
        found.append(mapping)
        return
    for key in sorted(mapping):
        walk_surfaces(mapping[key], found)


def is_converged(surface: object, uris: set[str]) -> bool:
    """True when a surface already shows the wallpaper folder."""
    choice = first_choice(surface)
    if choice is None or choice.get("Provider") != _IMAGE_PROVIDER:
        return False
    return is_folder_choice(choice) and choice_url(choice) in uris


def folder_uris(folder: str | Path) -> set[str]:
    """URL forms the store uses for a folder choice.

    ``desktoppr`` appends ``/.`` so macOS keeps treating the path as a folder;
    choices written by the System Settings picker omit it.  Both resolve to the
    same folder, so either counts as converged.
    """
    uri = Path(folder).as_uri()
    return {uri, f"{uri}/."}


def converged_surface(
    template_surface: Mapping[str, Any],
    target_url: str,
    now: datetime.datetime,
    previous: object,
) -> dict[str, Any]:
    """Build a surface that shows ``target_url``, reusing the template's shape."""
    surface: dict[str, Any] = {
        "Content": deepcopy(template_surface["Content"]),
        "LastSet": now,
    }
    choice = first_choice(surface)
    config = choice_config(choice)
    if choice is None or config is None:
        _fail("wallpaper folder choice template is missing its Configuration blob")
    url = cast("dict[str, Any]", config["url"])
    url["relative"] = target_url
    choice["Configuration"] = plistlib.dumps(config, fmt=plistlib.FMT_BINARY)
    if isinstance(previous, Mapping) and isinstance(
        cast("Mapping[str, Any]", previous).get("LastUse"), datetime.datetime
    ):
        surface["LastUse"] = cast("Mapping[str, Any]", previous)["LastUse"]
    return surface


def find_template(surfaces: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the first image-folder surface in the store, or None."""
    for node in surfaces:
        for key in _SURFACE_KEYS:
            surface = node.get(key)
            choice = first_choice(surface)
            if choice is None or choice.get("Provider") != _IMAGE_PROVIDER:
                continue
            if is_folder_choice(choice):
                return surface if isinstance(surface, dict) else None
    return None


def surface_last_set(template_surface: Mapping[str, Any]) -> datetime.datetime:
    """Current time in the type the store uses for LastSet timestamps."""
    if not isinstance(template_surface.get("LastSet"), datetime.datetime):
        _fail("wallpaper surface template has no LastSet timestamp to mirror")
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None, microsecond=0)


def write_atomically(store_path: Path, payload: bytes) -> None:
    """Replace the store through a sibling temp file, keeping one backup."""
    backup_path = store_path.parent / f"{store_path.name}.nucleus.bak"
    try:
        if not backup_path.exists():
            shutil.copy2(store_path, backup_path)
        temp_path = store_path.parent / f".{store_path.name}.nucleus.tmp"
        temp_path.write_bytes(payload)
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, store_path)
    except OSError as error:
        if error.errno in _REFUSAL_ERRNOS:
            raise StoreNotWritable(str(error)) from error
        raise


def converge(store_path: Path, folder: str) -> int:
    """Sync the desktop and lock-screen surfaces in the store with the folder."""
    if not store_path.is_file():
        _fail(
            f"wallpaper store not found at {store_path}, set the wallpaper folder once in System Settings"
        )
    original = cast("dict[str, Any]", plistlib.loads(store_path.read_bytes()))

    surfaces: list[dict[str, Any]] = []
    walk_surfaces(original, surfaces)
    if not surfaces:
        _fail(f"wallpaper store at {store_path} holds no Desktop or Idle surfaces")

    template_surface = find_template(surfaces)
    if template_surface is None:
        _fail(
            f"wallpaper store at {store_path} holds no image folder choice to copy, "
            "set the wallpaper folder once in System Settings"
        )

    template_url = choice_url(first_choice(template_surface))
    if template_url is None:
        _fail("wallpaper folder choice template is missing url.relative")
    suffix = "/." if template_url.endswith("/.") else ""
    target_url = f"{Path(folder).as_uri()}{suffix}"
    uris = folder_uris(folder)

    updated = deepcopy(original)
    updated_surfaces: list[dict[str, Any]] = []
    walk_surfaces(updated, updated_surfaces)
    now = surface_last_set(template_surface)
    changed_count = 0
    for node in updated_surfaces:
        for key in _SURFACE_KEYS:
            if key == "Desktop" and key not in node:
                # Space and display nodes carry Desktop; AllSpacesAndDisplays
                # carries the Idle surface alone and must not gain a Desktop.
                continue
            if is_converged(node.get(key), uris):
                continue
            node[key] = converged_surface(
                template_surface, target_url, now, node.get(key)
            )
            changed_count += 1

    if updated == original:
        print(
            f"wallpaper store already synced with the folder wallpaper, "
            f"surfaces: {len(surfaces)}"
        )
        return 0

    try:
        write_atomically(store_path, plistlib.dumps(updated, fmt=plistlib.FMT_BINARY))
    except StoreNotWritable as error:
        print(
            f"wallpaper-store: macOS refused write access to {store_path}, {error}, "
            "choose the wallpaper folder once under System Settings > Wallpaper > Screen Saver "
            "to sync the lock screen",
            file=sys.stderr,
        )
        return _EXIT_REFUSED
    print(f"synced {changed_count} lock-screen and desktop surfaces with {target_url}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the wallpaper-store convergence command and return its exit code."""
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 2:
        print(
            "wallpaper-store: usage: python -m nucleus_macos.wallpaper_store <store-plist> <wallpaper-folder>",
            file=sys.stderr,
        )
        return 1
    try:
        return converge(Path(arguments[0]), arguments[1])
    except WallpaperStoreError as error:
        print(f"wallpaper-store: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

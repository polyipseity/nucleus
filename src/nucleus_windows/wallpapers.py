"""Deploying the overlay wallpapers and dropping the deployed ones that left it.

``sync_inventory`` materializes every user's overlay wallpapers and reports the
first deployed file, and ``remove_stale`` deletes deployed files no overlay names
any more.

The decryptor is supplied by the caller because the identity chain lives in the
secrets port; a second copy of that chain here would drift from the first.
"""

import os
import re
import stat
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

from nucleus.core import output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("WallpaperError", "plaintext", "remove_stale", "sync_inventory")

"""The overlay config directory the wallpapers live under."""
_CONFIG = "wallpapers"

"""The overlay entry holding SOPS-encrypted blobs."""
_ENCRYPTED = "encrypted"

"""The overlay entry holding plain images, which are linked rather than copied."""
_PLAIN = "wallpapers"

"""The image names the plain overlay accepts, matched case-insensitively."""
_IMAGE_NAME = re.compile(r"\.(gif|jpe?g|png|webp)$", re.IGNORECASE)

"""The extension that is never a wallpaper: Windows writes theme metadata beside one."""
_THEME_SUFFIX = ".xml"

"""The folder inside every user home that holds the deployed wallpapers."""
_PICTURES = ("Pictures", "wallpapers")

"""Where Windows keeps the profile of a user other than the invoking one."""
_PROFILES = Path("C:/Users")

"""The mode a deployed decrypted wallpaper carries once materialized."""
_READ_ONLY = 0o444

"""The mode a deployed wallpaper carries while it is being replaced."""
_WRITABLE = 0o644

"""The command label the stale-removal line carries."""
_WALLPAPER_COMMAND = "wallpapers"

"""The command label the inventory lines carry."""
_SYNC_COMMAND = "wallpaper-inventory"

"""The label the delete-protection error carries."""
_SYNC_CONTEXT = "Sync-WallpaperInventory"


class WallpaperError(Exception):
    """A wallpaper inventory that cannot be read, deployed, or protected."""


def remove_stale(output_dir: Path, *, repo_root: Path, user: str) -> None:
    """Delete every deployed wallpaper that ``user``'s overlay no longer names.

    A missing ``output_dir``, or an overlay with no wallpaper sources at all, is
    an answer rather than a fault, so both return without touching anything.
    Theme metadata (``*.xml``) is never a wallpaper and always stays.
    """
    if not output_dir.is_dir():
        return
    managed = {
        Path(blob).stem.casefold() for blob in _encrypted_blob_list(repo_root, user)
    }
    managed.update(name.casefold() for name in _plain_file_list(repo_root, user))
    if not managed:
        return
    for deployed in _deployed_files(output_dir):
        if deployed.suffix.casefold() == _THEME_SUFFIX:
            continue
        if deployed.name.casefold() in managed:
            continue
        try:
            # WHY: a wallpaper frozen read-only by :func:`sync_inventory` is
            # exactly what a stale removal meets, so it is made writable first.
            if not deployed.is_symlink():
                _make_writable(deployed)
            deployed.unlink()
        except OSError as error:
            _emit(
                _WALLPAPER_COMMAND,
                f"failed to remove stale wallpaper '{deployed.name}': {error}",
                Level.WARNING,
            )
            continue
        _emit(_WALLPAPER_COMMAND, f"Removed stale wallpaper: {deployed.name}", None)


def plaintext(
    blob: Path,
    *,
    decrypt: Callable[[Path], Mapping[str, JSON]],
) -> bytes:
    """Decrypt one wallpaper blob and return its plaintext bytes.

    ``decrypt`` receives the encrypted blob path and returns its decrypted
    document, whose ``data`` string carries the image bytes in latin-1.

    Raises:
        TypeError: When the decrypted document carries no string ``data``.
    """
    document = decrypt(blob)
    rendered = document.get("data")
    if not isinstance(rendered, str):
        raise TypeError(f"decrypted {blob} carries no data")
    return rendered.encode("latin-1")


def sync_inventory(
    *,
    repo_root: Path,
    users: Sequence[str],
    decrypt: Callable[[Path], bytes],
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> Path | None:
    """Deploy every overlay wallpaper of ``users`` and return the first one.

    ``decrypt`` receives the encrypted blob path and returns its plaintext, which
    is written to the deployed path and marked read-only. Encrypted blobs are
    materialized before plain images, and plain images are symlinked, so the
    first deployed path names whichever came first in that order.

    ``None`` means no user had a wallpaper source; a user whose overlay is empty
    is reported and skipped instead.
    """
    active: Path | None = None
    for user in sorted(users):
        blobs = _encrypted_blob_list(repo_root, user)
        plain = _plain_file_list(repo_root, user)
        if not blobs and not plain:
            _emit(
                _SYNC_COMMAND,
                f"No overlay wallpaper sources found for user {user}; skipping.",
                None,
            )
            continue
        output_dir = _pictures_dir(user)
        output_dir.mkdir(parents=True, exist_ok=True)
        for blob in blobs:
            output_path = output_dir / Path(blob).stem
            source = _resolve_file(repo_root, user, f"{_ENCRYPTED}/{blob}")
            if output_path.exists():
                _make_writable(output_path)
            _emit(
                _SYNC_COMMAND,
                f"Materializing wallpaper for {user}: {output_path.name}",
                None,
            )
            output_path.write_bytes(decrypt(source))
            if output_path.exists():
                _make_read_only(output_path)
            if active is None:
                active = output_path
        for name in plain:
            output_path = output_dir / name
            _emit(
                _SYNC_COMMAND,
                f"Linking unencrypted wallpaper for {user}: {name}",
                None,
            )
            _link(_resolve_file(repo_root, user, f"{_PLAIN}/{name}"), output_path)
            if output_path.exists():
                _protect_symlink(output_path, report=report, stage=stage)
                if active is None:
                    active = output_path
    if active is None:
        _emit(
            _SYNC_COMMAND,
            "No overlay wallpaper sources found for specified users; "
            "skipping wallpaper sync.",
            None,
        )
        return None
    _emit(_SYNC_COMMAND, "Wallpaper sync complete.", None)
    return active


def _encrypted_blob_list(repo_root: Path, user: str) -> tuple[str, ...]:
    """Return the sorted SOPS blob names under ``user``'s ``encrypted`` entry."""
    entry = _resolve_entry(repo_root, user, _ENCRYPTED)
    return tuple(
        sorted(_entry_names(entry, lambda name: name.casefold().endswith(".sops")))
    )


def _plain_file_list(repo_root: Path, user: str) -> tuple[str, ...]:
    """Return the sorted image names under ``user``'s ``wallpapers`` entry."""
    entry = _resolve_entry(repo_root, user, _PLAIN)
    return tuple(
        sorted(_entry_names(entry, lambda name: _IMAGE_NAME.search(name) is not None))
    )


def _entry_names(directory: Path, accept: Callable[[str], bool]) -> Iterator[str]:
    """Yield the names of the files directly under ``directory`` that ``accept`` takes."""
    if not directory.is_dir():
        return
    for entry in directory.iterdir():
        if entry.is_file() and accept(entry.name):
            yield entry.name


def _deployed_files(output_dir: Path) -> Iterator[Path]:
    """Yield the non-directory entries of ``output_dir`` in name order."""
    for entry in sorted(output_dir.iterdir()):
        if not entry.is_dir():
            yield entry


def _resolve_entry(repo_root: Path, user: str, entry_name: str) -> Path:
    """Return the per-user, else default, overlay entry named ``entry_name``."""
    per_user = repo_root / "src" / "users" / user / _CONFIG / entry_name
    default = repo_root / "src" / "users" / "default" / _CONFIG / entry_name
    for candidate in (per_user, default):
        if candidate.exists():
            return candidate
    raise WallpaperError(
        f"Resolve-UserConfigFirstLevelEntry: no source found for user '{user}', "
        f"config '{_CONFIG}', entry '{entry_name}' "
        f"(tried '{per_user}' and '{default}')"
    )


def _resolve_file(repo_root: Path, user: str, relative: str) -> Path:
    """Return the overlay file ``relative`` names, per-user entry first then default.

    Only the first path segment is overlay-merged; the rest resolves inside the
    entry that segment selected.
    """
    segment, _, rest = relative.partition("/")
    per_user = repo_root / "src" / "users" / user / _CONFIG / segment
    default = repo_root / "src" / "users" / "default" / _CONFIG / segment
    if per_user.exists():
        entry = per_user
    elif default.exists():
        entry = default
    else:
        raise WallpaperError(
            f"Resolve-UserConfigFile: no first-level entry for user '{user}', "
            f"config '{_CONFIG}', relative path '{relative}' "
            f"(tried '{per_user}' and '{default}')"
        )
    resolved = entry / rest if rest else entry
    if resolved.exists():
        return resolved
    raise WallpaperError(
        f"Resolve-UserConfigFile: no source found for user '{user}', config "
        f"'{_CONFIG}', relative path '{relative}' (resolved '{resolved}')"
    )


def _pictures_dir(user: str) -> Path:
    """Return ``user``'s deployed-wallpaper directory.

    WHY: a user other than the invoking one resolves to ``C:/Users/<user>``,
    while every other host reaches the invoking user's folder through the
    environment's own home. ``HOME`` names that home, and ``Path.home()`` ignores
    it on Windows, where ``ntpath`` resolves ``~`` from ``USERPROFILE``.
    """
    configured = os.environ.get("HOME")
    home = Path(configured) if bool(configured) else Path.home()
    if home.name.casefold() != user.casefold():
        home = _PROFILES / user
    return home.joinpath(*_PICTURES)


def _link(source: Path, target: Path) -> None:
    """Replace ``target`` with a symlink to ``source``."""
    if target.is_symlink() or target.exists():
        target.unlink()
    target.symlink_to(source)


def _make_writable(path: Path) -> None:
    """Clear ``path``'s read-only mode so the decrypted bytes can replace it."""
    if not path.stat().st_mode & stat.S_IWUSR:
        path.chmod(_WRITABLE)


def _make_read_only(path: Path) -> None:
    """Mark ``path`` read-only."""
    path.chmod(_READ_ONLY)


def _protect_symlink(
    path: Path, *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Deny the invoking user the delete permission on the symlink ``path``.

    WHY: ``icacls`` with ``/L /deny`` is an ACL operation on a link's own
    security descriptor. Windows alone has that security model, so a
    non-Windows run performs nothing and the ACL failure stays unreachable there.
    """
    if sys.platform != "win32":
        return
    completed = stream.run(
        (
            process.executable("icacls"),
            str(path),
            "/L",
            "/deny",
            f"{_principal()}:(D)",
        ),
        display=stream.Display.LIVE,
        label=_WALLPAPER_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        # WHY both streams: the message reports the full failure text, so
        # stdout and stderr are collected together.
        message = (
            f"could not apply delete-protection ACL to {path} : "
            f"{completed.stdout}{completed.stderr}"
        )
        _emit(_SYNC_CONTEXT, message, Level.ERROR)
        raise WallpaperError(message)


def _principal() -> str:
    """Return the invoking user as ``icacls`` names it, ``DOMAIN\\user``."""
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def _emit(command: str, message: str, level: Level | None) -> None:
    """Write one console line for ``command`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

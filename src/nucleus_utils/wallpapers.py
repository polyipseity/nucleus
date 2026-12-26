"""Provisioning the managed wallpaper gallery, then pointing the desktop at it.

One gallery folder holds the managed wallpapers: the decrypted SOPS blobs copied
out of the runtime secret directory, the plain overlay images linked beside
them, and nothing the overlay no longer names. Each host then points its own
wallpaper surface at that folder: ``desktoppr`` folder mode on macOS, with the
lock-screen store converged beside it, and a ``wallpaper-gallery.xml`` slideshow
on GNOME.

WHY the folder is locked between runs: managed wallpaper content must not be
modified outside activation, and macOS would otherwise let any process rename or
delete the folder. The lock clears for the rewrite and returns on every exit
path, including the failures.

WHY the two source sets arrive as arguments: the build already evaluates the
wallpaper overlay to generate the SOPS secrets, so the gallery names come from
that same evaluation. A second runtime overlay lookup would be a second answer
to the same question, and an unresolvable overlay would be indistinguishable
from a removed overlay entry.
"""

import filecmp
import importlib.util
import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, cast

from nucleus.core import jsonio, output, repo, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus.core.symlinks import (
    ManagedSymlinkError,
    SymlinkFlagError,
    ensure_symlink,
    unprotect_symlink,
)
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("WallpaperError", "run")

"""The label every line this verb writes carries."""
_LABEL = "provision-wallpaper"

"""The directory mode the gallery carries between runs."""
_LOCKED_DIR = 0o555

"""The directory mode the gallery carries while activation rewrites it."""
_WRITABLE_DIR = 0o755

"""The mode a managed wallpaper carries so nothing writes it outside activation."""
_READ_ONLY = 0o444

"""The GNOME slideshow descriptor, written beside the images it names."""
_GALLERY = "wallpaper-gallery.xml"

"""The extension that is never a wallpaper: the GNOME descriptor itself."""
_GALLERY_SUFFIX = ".xml"

"""The macOS binary that sets the desktop picture from a folder."""
_CHFLAGS = "/usr/bin/chflags"

"""The macOS store holding the desktop and lock-screen surfaces."""
_WALLPAPER_STORE = "Library/Application Support/com.apple.wallpaper/Store/Index.plist"

"""The exit status the store converge uses when macOS refuses the write."""
_STORE_REFUSED = 3

"""The source root holding the bundled and checkout Python packages."""
_SOURCE_ROOT = Path(__file__).resolve().parents[1]

"""The options :func:`_parse` accepts, each taking one value."""
_OPTIONS = (
    "--converge",
    "--desktoppr",
    "--items",
    "--pictures",
    "--plain",
    "--sops-dir",
)


class WallpaperError(Exception):
    """A gallery that cannot be laid down or pointed at."""


@dataclass(frozen=True, slots=True)
class _Item:
    """One decrypted secret and the gallery file it becomes."""

    secret: str
    wallpaper: str


@dataclass(frozen=True, slots=True)
class _Plain:
    """One plain overlay image and the gallery link that carries it."""

    name: str
    source: str


@dataclass(frozen=True, slots=True)
class _Request:
    """Everything one provision pass needs, already narrowed."""

    pictures: Path
    sops_dir: Path
    desktoppr: Path | None
    converge: str
    items: tuple[_Item, ...]
    plain: tuple[_Plain, ...]


def run(args: tuple[str, ...]) -> int:
    """Dispatch one wallpaper verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.WALLPAPER)
        return 0
    if args[0] != "provision":
        error(f"unknown verb: {args[0]}")
        sys.stderr.write(usage.WALLPAPER)
        return 1
    request = _parse(args[1:])
    if request is None:
        return 1
    try:
        return 0 if _provision(request) else 1
    except WallpaperError as cause:
        error(str(cause))
        return 1


def _provision(request: _Request) -> bool:
    """Rewrite the gallery, then point this host's wallpaper surface at it."""
    _prepare(request.pictures)
    if not _copy_items(request):
        _lock(request.pictures)
        return False
    _link_plain(request)
    _remove_stale(request)
    if not _has_wallpapers(request.pictures):
        _fail(
            request.pictures,
            f"no decrypted wallpapers found in {request.pictures}; "
            "cannot apply wallpaper gallery.",
        )
    _assign(request)
    _lock(request.pictures)
    return True


def _prepare(pictures: Path) -> None:
    """Clear the lock and lay the gallery directory down.

    A symlink or a non-directory at the path is refused, so nothing this verb
    writes or removes can land outside the managed gallery.

    Raises:
        WallpaperError: When the path is not a writable managed directory.
    """
    if pictures.is_symlink():
        _fail(
            pictures,
            f"wallpaper directory path {pictures} is a symlink; "
            "refusing to manage wallpapers there.",
        )
    if pictures.exists() and not pictures.is_dir():
        _fail(pictures, f"wallpaper path {pictures} exists but is not a directory.")
    if pictures.is_dir():
        _chflags(
            pictures,
            immutable=False,
            message=(
                f"failed to clear immutable flag on wallpaper directory {pictures} "
                "before managed updates."
            ),
        )
        _chmod(
            pictures,
            _WRITABLE_DIR,
            message=(
                f"failed to restore writable mode on wallpaper directory {pictures} "
                "before managed updates."
            ),
        )
    pictures.mkdir(parents=True, exist_ok=True)
    _chmod(
        pictures, _WRITABLE_DIR, message=f"failed to set writable mode on {pictures}."
    )
    _chflags(
        pictures,
        immutable=False,
        message=(
            f"failed to clear immutable flag on wallpaper directory {pictures} "
            "after create."
        ),
    )


def _copy_items(request: _Request) -> bool:
    """Copy each decrypted secret into the gallery, replacing a stale copy.

    WHY a copy rather than a link: the secret directory belongs to the secret
    agent, and GUI consumers need an ordinary file under the pictures folder.

    Returns:
        Whether every item was copied. A missing secret or a refused target is
        reported and stops the pass.
    """
    for item in request.items:
        secret = request.sops_dir / item.secret
        target = request.pictures / item.wallpaper
        if not secret.is_file():
            _warn(
                f"missing decrypted secret at {secret}; cannot apply wallpaper gallery."
            )
            return False
        if target.parent != request.pictures:
            _warn(f"refusing to write wallpaper outside {request.pictures}: {target}")
            return False
        if (
            target.is_symlink()
            or not target.is_file()
            or not _same_bytes(secret, target)
        ):
            _replace_with_copy(secret, target)
    return True


def _replace_with_copy(source: Path, target: Path) -> None:
    """Write the copy beside the target, then rename it into place.

    The descriptor is 0444: managed wallpaper content must not be modified
    outside activation, and GUI consumers and desktoppr need only read access.
    """
    temporary = target.with_name(f".{target.name}.{_LABEL}")
    shutil.copyfile(source, temporary)
    temporary.chmod(_READ_ONLY)
    os.replace(temporary, target)


def _link_plain(request: _Request) -> None:
    """Point one gallery link at each plain overlay image.

    The sources arrive repo-relative because the build evaluates to a read-only
    store snapshot, so they are resolved against the live checkout here.

    Raises:
        WallpaperError: When the checkout or a source is missing, or a target is
            outside the gallery.
    """
    try:
        root = repo.repository_root()
    except repo.RepositoryError as cause:
        _fail(request.pictures, f"could not resolve the live repo root: {cause}")
    for entry in request.plain:
        target = request.pictures / entry.name
        if target.parent != request.pictures:
            _fail(
                request.pictures,
                f"refusing to write wallpaper outside {request.pictures}: {target}",
            )
        source = root / entry.source
        if not source.is_file():
            _fail(
                request.pictures,
                f"wallpaper source {source} is missing; cannot link {entry.name}.",
            )
        try:
            ensure_symlink(_LABEL, source, target)
        except (ManagedSymlinkError, SymlinkFlagError) as cause:
            _fail(request.pictures, str(cause))


def _remove_stale(request: _Request) -> None:
    """Drop every gallery entry the overlay no longer names.

    WHY the two sets decide rather than each candidate being resolved: an
    unresolvable overlay is indistinguishable from a removed overlay entry, and
    the cleanup would then delete decrypted wallpapers. The build computed these
    sets, so anything outside them is stale by construction.

    Raises:
        WallpaperError: When a stale link cannot be unprotected.
    """
    decrypted = {item.wallpaper for item in request.items}
    plain = {entry.name for entry in request.plain}
    for entry in sorted(request.pictures.iterdir()):
        if entry.name.endswith(_GALLERY_SUFFIX):
            continue
        if entry.is_symlink():
            if entry.name in plain:
                continue
            try:
                unprotect_symlink(_LABEL, entry)
            except SymlinkFlagError as cause:
                _fail(request.pictures, str(cause))
            entry.unlink()
            _say(
                f"removed stale wallpaper symlink {entry.name} "
                "(no matching overlay source)."
            )
            continue
        if not entry.is_file() or entry.name in decrypted:
            continue
        entry.unlink()
        _say(f"removed stale wallpaper {entry.name} (no matching overlay source).")


def _assign(request: _Request) -> None:
    """Point this host's wallpaper surface at the gallery.

    Raises:
        WallpaperError: When the surface cannot be set.
    """
    if sys.platform == "darwin":
        _assign_macos(request)
        return
    if shutil.which("gsettings") is not None:
        _assign_gnome(request)


def _assign_macos(request: _Request) -> None:
    """Set the desktop through desktoppr, then converge the lock-screen store.

    Raises:
        WallpaperError: When desktoppr or the store converge fails.
    """
    resolved = request.pictures.resolve()
    # WHY the trailing dot: desktoppr reads a bare directory path as its parent,
    # so appending '/.' preserves the intended folder for every Space.
    target = f"{resolved}/."
    if request.desktoppr is None or not os.access(request.desktoppr, os.X_OK):
        _fail(
            request.pictures,
            f"{_LABEL}: desktoppr is not executable at {request.desktoppr}; "
            "cannot set macOS wallpaper gallery.",
        )
    if not resolved.is_dir():
        _fail(
            request.pictures,
            f"{_LABEL}: resolved wallpaper directory is not a folder: {resolved}",
        )
    completed = stream.run(
        (str(request.desktoppr), "all", target),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        _fail(
            request.pictures,
            f"{_LABEL}: desktoppr failed to set wallpaper directory {target}.",
        )
    _converge_lock_screen(request, resolved)
    # WHY: WallpaperAgent caches the folder contents in memory, so a newly
    # provisioned wallpaper is otherwise invisible until it restarts; killing a
    # process that is not running is not a failure.
    stream.run(
        ("/usr/bin/killall", "WallpaperAgent"),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )


def _converge_lock_screen(request: _Request, folder: Path) -> None:
    """Rewrite the wallpaper store so the lock screen follows the desktop.

    desktoppr writes the desktop surface only, so the lock-screen surface, and
    any Space or display left on an older picture, keep it. The pre-login
    FileVault wallpaper is exported by macOS and SIP protects Preboot, so
    nucleus never writes it.

    Raises:
        WallpaperError: When the converge module is missing or reports a failure
            other than macOS refusing the store.
    """
    if importlib.util.find_spec(request.converge) is None:
        _fail(
            request.pictures,
            f"{_LABEL}: the wallpaper store converge module is missing: "
            f"{request.converge}.",
        )
    store = Path.home() / _WALLPAPER_STORE
    environment = dict(os.environ)
    source = str(_SOURCE_ROOT)
    existing = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = (
        f"{source}{os.pathsep}{existing}" if existing != "" else source
    )
    completed = stream.run(
        (sys.executable, "-m", request.converge, str(store), str(folder)),
        display=stream.Display.LIVE,
        label=_LABEL,
        env=environment,
        check=False,
    )
    if completed.ok:
        return
    if completed.returncode == _STORE_REFUSED:
        # WHY a warning: macOS locking the store is not a convergence this verb
        # can repair, and failing a whole apply over a wallpaper would be worse.
        _warn(
            "macOS refused write access to the wallpaper store; set a screen saver "
            f"that uses {folder} once in System Settings > Wallpaper > Screen Saver "
            "to sync the lock screen."
        )
        return
    _fail(
        request.pictures,
        f"{_LABEL}: failed to sync the macOS lock-screen wallpaper with the desktop "
        f"wallpaper (exit {completed.returncode}).",
    )


def _assign_gnome(request: _Request) -> None:
    """Write the gallery slideshow and point both GNOME picture keys at it.

    Each image displays for 595 s with a 5 s overlay transition, ten minutes per
    slide.

    Raises:
        WallpaperError: When a picture key cannot be set.
    """
    gallery = request.pictures / _GALLERY
    temporary = gallery.with_name(f".{_GALLERY}.{_LABEL}")
    temporary.write_text(_gallery(_wallpapers(request.pictures)), encoding="utf-8")
    # The descriptor is regenerated on every activation and GUI consumers need
    # only read access; immutability keeps a manual edit from outranking it.
    temporary.chmod(_READ_ONLY)
    os.replace(temporary, gallery)
    for key in ("picture-uri", "picture-uri-dark"):
        completed = stream.run(
            (
                "gsettings",
                "set",
                "org.gnome.desktop.background",
                key,
                f"file://{gallery}",
            ),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            _fail(
                request.pictures,
                f"{_LABEL}: failed to set GNOME {key} to wallpaper gallery XML.",
            )


def _gallery(images: Sequence[Path]) -> str:
    """Return the GNOME slideshow descriptor naming ``images`` in order."""
    first = images[0]
    previous = images[0]
    body: list[str] = ['<?xml version="1.0" encoding="UTF-8"?>', "<background>"]
    for image in images:
        if previous != image:
            body.append(_transition(previous, image))
        body.append(
            f"  <static>\n    <duration>595.0</duration>\n    <file>{image}</file>\n  </static>"
        )
        previous = image
    body.append(_transition(previous, first))
    body.append("</background>")
    return "\n".join(body) + "\n"


def _transition(source: Path, target: Path) -> str:
    """Return one overlay transition between two slides."""
    return (
        '  <transition type="overlay">\n'
        "    <duration>5.0</duration>\n"
        f"    <from>{source}</from>\n"
        f"    <to>{target}</to>\n"
        "  </transition>"
    )


def _wallpapers(pictures: Path) -> tuple[Path, ...]:
    """Return the gallery entries that are wallpapers, sorted by name."""
    return tuple(
        entry
        for entry in sorted(pictures.iterdir())
        if not entry.name.endswith(_GALLERY_SUFFIX)
        and (entry.is_file() or entry.is_symlink())
    )


def _has_wallpapers(pictures: Path) -> bool:
    """Return whether the gallery still holds at least one wallpaper."""
    return bool(_wallpapers(pictures))


def _lock(pictures: Path) -> None:
    """Make the gallery read-only and immutable on macOS.

    WHY only macOS: the immutable flag is the only way to stop another process
    renaming the folder, and a Linux activation has neither the capability nor
    the binary, so NixOS enforces the same contract by detection instead.

    Raises:
        WallpaperError: When the mode or the flag cannot be set.
    """
    if sys.platform != "darwin" or not pictures.is_dir():
        return
    _chmod(
        pictures,
        _LOCKED_DIR,
        message=f"failed to set read-only mode on wallpaper directory {pictures}.",
    )
    _chflags(
        pictures,
        immutable=True,
        message=f"failed to set immutable flag on wallpaper directory {pictures}.",
    )


def _chmod(path: Path, mode: int, *, message: str) -> None:
    """Set ``mode`` on ``path``, raising the message its caller wrote.

    Raises:
        WallpaperError: When the mode change is refused.
    """
    try:
        path.chmod(mode)
    except OSError as cause:
        raise WallpaperError(f"{message} ({cause.strerror})") from cause


def _chflags(path: Path, *, immutable: bool, message: str) -> None:
    """Apply or clear the Darwin immutable flag on ``path``, doing nothing elsewhere.

    WHY not ``nucleus.core.symlinks``: that helper passes ``-h`` because it acts
    on links, while this acts on the gallery directory itself.

    Raises:
        WallpaperError: When ``chflags`` refuses the change.
    """
    if sys.platform != "darwin":
        return
    completed = stream.run(
        (_CHFLAGS, "uchg" if immutable else "nouchg", str(path)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
    )
    if not completed.ok:
        raise WallpaperError(f"{message} ({completed.stderr.strip()})")


def _same_bytes(left: Path, right: Path) -> bool:
    """Return whether two files hold the same bytes."""
    return filecmp.cmp(left, right, shallow=False)


def _fail(pictures: Path, message: str) -> NoReturn:
    """Re-lock the gallery, then report why provisioning stopped.

    Raises:
        WallpaperError: Always, carrying ``message``.
    """
    try:
        _lock(pictures)
    except WallpaperError as cause:
        # WHY both lines: the re-lock failure says the gallery is left writable,
        # which an operator has to know, and the primary error is why it stopped.
        error(str(cause))
    raise WallpaperError(message)


def _say(message: str) -> None:
    """Write one informational F1 line under the label the script carried."""
    output.emit(
        _LABEL,
        message,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _warn(message: str) -> None:
    """Write one warning F1 line under the label the script carried."""
    output.emit(
        _LABEL,
        message,
        level=Level.WARNING,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _parse(args: Sequence[str]) -> _Request | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token not in _OPTIONS or index + 1 >= len(args):
            error(f"unknown option: {token}")
            sys.stderr.write(usage.WALLPAPER)
            return None
        values[token] = args[index + 1]
        index += 2
    for option in _OPTIONS:
        if option not in values:
            error(f"missing option: {option}")
            sys.stderr.write(usage.WALLPAPER)
            return None
    items = _items(values["--items"])
    if items is None:
        return None
    plain = _plain(values["--plain"])
    if plain is None:
        return None
    desktoppr = values["--desktoppr"]
    return _Request(
        pictures=Path(values["--pictures"]),
        sops_dir=Path(values["--sops-dir"]),
        desktoppr=Path(desktoppr) if desktoppr else None,
        converge=values["--converge"],
        items=items,
        plain=plain,
    )


def _items(document: str) -> tuple[_Item, ...] | None:
    """Narrow the JSON item list to secret-to-gallery pairs."""
    parsed = _document(document, "--items")
    if parsed is None:
        return None
    items: list[_Item] = []
    for entry in parsed:
        row = _row(entry, ("secretName", "wallpaperName"), "--items")
        if row is None:
            return None
        items.append(_Item(secret=row[0], wallpaper=row[1]))
    return tuple(items)


def _plain(document: str) -> tuple[_Plain, ...] | None:
    """Narrow the JSON plain list to name-to-source pairs."""
    parsed = _document(document, "--plain")
    if parsed is None:
        return None
    entries: list[_Plain] = []
    for entry in parsed:
        row = _row(entry, ("fileName", "sourcePath"), "--plain")
        if row is None:
            return None
        entries.append(_Plain(name=row[0], source=row[1]))
    return tuple(entries)


def _document(document: str, source: str) -> tuple[JSON, ...] | None:
    """Parse ``document`` as a JSON array, reporting anything else."""
    try:
        parsed = jsonio.loads(document, source=source)
    except ValueError as cause:
        error(str(cause))
        return None
    if not isinstance(parsed, list):
        error(f"{source}: expected a JSON array of objects")
        return None
    return tuple(parsed)


def _row(entry: JSON, keys: tuple[str, ...], source: str) -> tuple[str, ...] | None:
    """Return ``entry``'s non-empty string fields ``keys``, reporting anything else."""
    if not isinstance(entry, dict):
        error(f"{source}: expected a JSON array of objects")
        return None
    # WHY the cast: the recursive `JSON` alias loses its key and value types
    # through the other union members, which `isinstance` has just excluded.
    row = cast("Mapping[str, JSON]", entry)
    values: list[str] = []
    for key in keys:
        value = row.get(key)
        if not isinstance(value, str) or not value:
            error(f"{source}: each entry needs a non-empty string '{key}'")
            return None
        values.append(value)
    return tuple(values)

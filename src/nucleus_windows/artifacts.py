"""Converge the pinned model and corpus artifacts.

Nothing here ships through a package manager, so each file is fetched from the
URL its lockfile section pins and verified against the SRI hash beside it before
it is moved into place. A download lands on a temporary file, so an interrupted
transfer is never mistaken for a good artifact.
"""

import base64
import hashlib
import os
import shutil
import tempfile
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio

"""Public API of this module."""
__all__ = (
    "SECTIONS",
    "Artifact",
    "ArtifactError",
    "converge",
    "sri_hash",
)


class ArtifactError(RuntimeError):
    """A pinned artifact could not be fetched, verified, or deployed."""


@dataclass(frozen=True, slots=True)
class Artifact:
    """One lockfile section and where its files belong."""

    section: str
    """The lockfile section holding the pins."""

    directory: tuple[str, ...]
    """The destination directory, relative to the nucleus user root."""

    archive: bool = False
    """Whether each entry is an unpacked archive rather than a single file."""


"""The sections this step converges."""
SECTIONS: tuple[Artifact, ...] = (
    Artifact(section="deepfilternet", directory=("models",)),
    Artifact(section="nltk", directory=("corpora", "nltk", "corpora"), archive=True),
    Artifact(section="qmd", directory=("models", "qmd")),
    Artifact(section="whisper", directory=("models",)),
)


def sri_hash(path: Path) -> str:
    """Return the SHA-256 of ``path`` in SRI form.

    Raises:
        ArtifactError: When the file cannot be read, because a hash of nothing
            would pin garbage.
    """
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 256), b""):
                digest.update(chunk)
    except OSError as error:
        raise ArtifactError(f"cannot hash {path}: {error}") from error
    return "sha256-" + base64.b64encode(digest.digest()).decode("ascii")


def _pins(lockfile: Mapping[str, object], section: str) -> Mapping[str, object]:
    """Return the entries of one lockfile section.

    Raises:
        ArtifactError: When the section is missing or holds no entry, so a
            mistyped section never reads as an empty one.
    """
    value = lockfile.get(section)
    if not isinstance(value, dict):
        raise ArtifactError(
            f"lockfile declares no {section} section, so there is nothing to pin"
        )
    return cast("Mapping[str, object]", value)


def converge(
    user_root: Path,
    lockfile: Mapping[str, object],
    *,
    enabled: bool,
    fetch: Callable[[str, Path], None] = shutil.copyfile,
    unpack: Callable[[Path, Path], None] | None = None,
) -> tuple[Path, ...]:
    """Converge every pinned artifact, returning the paths that changed.

    ``enabled`` false removes the deployed copies instead.

    Raises:
        ArtifactError: When a pin is incomplete, a fetch fails, or the fetched
            bytes do not match the pin.
    """
    changed: list[Path] = []
    for artifact in SECTIONS:
        pins = _pins(lockfile, artifact.section)
        directory = user_root.joinpath(*artifact.directory)
        for name in sorted(pins):
            pin = pins[name]
            if not isinstance(pin, dict):
                raise ArtifactError(
                    f"{artifact.section}.{name} must be an object declaring url "
                    "and hash"
                )
            entry = cast("Mapping[str, object]", pin)
            url = entry.get("url")
            expected = entry.get("hash")
            if not isinstance(url, str) or not isinstance(expected, str):
                raise ArtifactError(
                    f"{artifact.section}.{name} must declare both url and hash"
                )
            destination = directory / name
            if not enabled:
                if destination.is_file():
                    destination.unlink()
                    changed.append(destination)
                continue
            if destination.is_file() and sri_hash(destination) == expected:
                continue
            if artifact.archive:
                _unpack(fetch, unpack, url, expected, directory)
            else:
                _place(fetch, url, expected, destination)
            changed.append(destination)
    return tuple(changed)


def _place(
    fetch: Callable[[str, Path], None],
    url: str,
    expected: str,
    destination: Path,
) -> None:
    """Fetch ``url``, verify it against ``expected``, then move it into place.

    Raises:
        ArtifactError: When the fetched bytes do not match the pin.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f"nucleus-{destination.name}-")
    # WHY close at once: mkstemp opens the file only to reserve the name, and
    # Windows refuses to replace or remove a file another handle still holds.
    os.close(handle)
    try:
        path = Path(temporary)
        fetch(url, path)
        found = sri_hash(path)
        if found != expected:
            raise ArtifactError(
                f"{destination.name} fetched as {found} but the lockfile pins "
                f"{expected}"
            )
        path.replace(destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _unpack(
    fetch: Callable[[str, Path], None],
    unpack: Callable[[Path, Path], None] | None,
    url: str,
    expected: str,
    directory: Path,
) -> None:
    """Fetch and unpack one archive into ``directory``.

    Raises:
        ArtifactError: When no unpacker was supplied or the bytes do not match.
    """
    if unpack is None:
        raise ArtifactError(f"unpacking {url} needs an unpacker")
    directory.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix="nucleus-archive-")
    # WHY close at once: mkstemp opens the file only to reserve the name, and
    # Windows refuses to replace or remove a file another handle still holds.
    os.close(handle)
    try:
        path = Path(temporary)
        fetch(url, path)
        found = sri_hash(path)
        if found != expected:
            raise ArtifactError(
                f"{url} fetched as {found} but the lockfile pins {expected}"
            )
        unpack(path, directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_lockfile(repo_root: Path) -> Mapping[str, object]:
    """Return the repository lockfile as an object.

    Raises:
        ArtifactError: When the file is missing or is not an object.
    """
    path = repo_root / "src" / "lockfiles" / "lockfile.json"
    if not path.is_file():
        raise ArtifactError(f"lockfile not found at {path}")
    value = jsonio.read(path)
    if not isinstance(value, dict):
        raise ArtifactError(f"{path} must be an object")
    return cast("Mapping[str, object]", value)


def download(url: str, destination: Path) -> None:
    """Fetch ``url`` into ``destination``.

    Raises:
        ArtifactError: When the transfer fails, naming the URL.
    """
    try:
        with urllib.request.urlopen(url) as response, destination.open("wb") as sink:
            shutil.copyfileobj(response, sink)
    except OSError as error:
        raise ArtifactError(f"cannot fetch {url}: {error}") from error

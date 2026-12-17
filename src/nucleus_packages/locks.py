"""Lockfile pins and desired-package lists shared by the managed installers.

Every installer resolves the same checkout files and reads one section of the
consolidated lockfile: ``bun``, ``cargo-binstall``, ``pi``, ``rustup``, or
``uv``. A pin is either a released version or a ``{source, rev}`` repository
pin, and the two are kept apart here so no installer has to guess.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, repo
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "Paths",
    "desired_entries",
    "discover",
    "object_of",
    "pin",
    "pin_fields",
    "read",
    "section",
    "text",
)

"""The consolidated lockfile, relative to the checkout."""
_LOCKFILE = Path("src", "lockfiles", "lockfile.json")

"""The manifest of packages allowed to run install lifecycle scripts."""
_ALLOWLIST = Path("src", "lockfiles", "lifecycle-allowlist.json")

"""The flake lock, the authoritative record of ``flake:<node>`` pins."""
_FLAKE_LOCK = Path("src", "flake.lock")


@dataclass(frozen=True, slots=True)
class Paths:
    """The checkout files an installer reads, each absent when unreachable."""

    root: Path | None
    """The live checkout, or ``None`` when none is recorded or reachable."""
    lockfile: Path | None
    """The consolidated lockfile, or ``None`` when there is none."""
    allowlist: Path | None
    """The lifecycle-script allowlist, or ``None`` when there is none."""
    flake_lock: Path | None
    """The flake lock, or ``None`` when there is none."""


def discover() -> Paths:
    """Return the checkout files the installers read.

    WHY an unreachable checkout is not an error: activation on a host with no
    recorded checkout still installs what the caller asked for, unpinned, which
    is what ``derive_repo_root`` failing under ``|| true`` left the shell to do.
    """
    try:
        root = repo.repository_root()
    except repo.RepositoryError:
        return Paths(None, None, None, None)
    return Paths(
        root=root,
        lockfile=_existing(root / _LOCKFILE),
        allowlist=_existing(root / _ALLOWLIST),
        flake_lock=_existing(root / _FLAKE_LOCK),
    )


def _existing(path: Path) -> Path | None:
    """Return ``path`` when it is a file, or ``None``."""
    return path if path.is_file() else None


def read(path: Path | None) -> JSON | None:
    """Return the JSON document at ``path``, or ``None`` when it carries no pin.

    WHY a malformed lockfile reads as absent: ``jq`` failing against it left the
    shell's pin empty and the package installed unpinned, which still converges
    the package, so the same fallback is kept here on purpose.
    """
    if path is None:
        return None
    try:
        return jsonio.read(path)
    except OSError, ValueError:
        return None


def object_of(value: JSON | None) -> dict[str, JSON] | None:
    """Return ``value`` as a JSON object, or ``None`` when it is another shape.

    WHY the cast: narrowing the recursive ``JSON`` alias through ``dict`` leaves
    its type arguments unbound, so the value ``isinstance`` proved is restored
    here and used by every reader below.
    """
    return cast("dict[str, JSON]", value) if isinstance(value, dict) else None


def section(document: JSON | None, name: str) -> Mapping[str, JSON]:
    """Return the lockfile section ``name``, or an empty mapping when it is absent."""
    if not isinstance(document, Mapping):
        return dict[str, JSON]()
    found = cast("Mapping[str, JSON]", document).get(name)
    if not isinstance(found, Mapping):
        return dict[str, JSON]()
    return cast("Mapping[str, JSON]", found)


def pin(document: JSON | None, name: str, key: str) -> JSON | None:
    """Return ``key``'s pin under the lockfile section ``name``, if any."""
    return section(document, name).get(key)


def pin_fields(value: JSON | None) -> tuple[str, str, str]:
    """Return the ``(version, source, rev)`` a lockfile pin carries.

    A string pin is a released version and an object pin is a repository
    ``{source, rev}`` pair. Any other shape contributes nothing, so the caller
    installs the bare name rather than inventing a spec from half a pin.
    """
    if isinstance(value, str):
        return (value, "", "")
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, JSON]", value)
        return (
            "",
            _string(mapping.get("source")),
            _string(mapping.get("rev")),
        )
    return ("", "", "")


def text(entry: Mapping[str, JSON], key: str) -> str:
    """Return ``entry[key]`` when it is a string, or ``""`` when it is unset."""
    return _string(entry.get(key))


def _string(value: JSON | None) -> str:
    """Return ``value`` when it is a string, or ``""``."""
    return value if isinstance(value, str) else ""


def desired_entries(document: str) -> list[Mapping[str, JSON]]:
    """Decode the desired-package array activation passes as one JSON argument.

    Raises:
        TypeError: When ``document`` is not a JSON array or an entry is not an
            object.
        ValueError: When ``document`` is not valid JSON.
    """
    parsed = jsonio.loads(document, source="desired packages")
    if not isinstance(parsed, list):
        raise TypeError("desired packages: not a JSON array")
    entries: list[Mapping[str, JSON]] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise TypeError("desired packages: an entry is not a JSON object")
        entries.append(cast("Mapping[str, JSON]", item))
    return entries

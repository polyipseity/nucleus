"""Refreshing the pinned prebuilt nix-index database."""

import base64
import os
import platform as host_platform
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import fs, jsonio, stream
from nucleus.core.jsonio import JSON
from nucleus_packages import console, locks

"""Public API of this module."""
__all__ = ("run",)

"""The label every line of this step carries."""
_LABEL = "nix-index"

"""The lockfile section naming the pinned database per platform."""
_SECTION = "nix-index-database"

"""The platforms a pinned database exists for, as ``<machine>-<system>``."""
_PINNED = frozenset({"aarch64-darwin", "x86_64-linux"})

"""The mode the installed database file carries."""
_FILE_MODE = 0o644


def run(argv: Sequence[str]) -> int:
    """Download the pinned database when the local copy's hash differs.

    Positional contract: ``<model-dir> <sha256sum> <jq> <lockfile>``, each of
    which the environment may supply instead as ``NIX_INDEX_MODEL_DIR``,
    ``NIX_INDEX_SHA256SUM``, ``NIX_INDEX_JQ``, or ``NIX_INDEX_LOCKFILE``. ``jq``
    stays in the list because the systemd unit and the activation pass it
    positionally; the lockfile is read here.

    WHY the hash check before the install: a partial or substituted download must
    never land as the local database, so the file is verified while it is still a
    temporary file and the last good database stays in place otherwise.
    """
    usage = (
        "usage: update-nix-index <model-dir> <sha256sum> <jq> <lockfile> "
        "[NIX_INDEX_MODEL_DIR] [NIX_INDEX_SHA256SUM] [NIX_INDEX_JQ] "
        "[NIX_INDEX_LOCKFILE]"
    )
    model_dir, sha256sum, lockfile = _arguments(argv, usage)
    target = _platform()
    if target not in _PINNED:
        console.say(
            f"no pinned nix-index database for {target}; skipping", label=_LABEL
        )
        return 0
    url, want = _pin(Path(lockfile), target)
    database = Path(model_dir) / "files"
    fs.ensure_dir(Path(model_dir))
    if database.is_file() and _digest(sha256sum, database) == want:
        console.say("database already current", label=_LABEL)
        return 0
    _download(url, want, sha256sum, database, target)
    console.done(label=_LABEL)
    return 0


def _arguments(argv: Sequence[str], usage: str) -> tuple[str, str, str]:
    """Return the model directory, hash tool, and lockfile, or report the usage.

    WHY the environment first: the systemd unit and the launchd agent call this
    with the four variables set, and the activation passes them positionally, so
    either source has to work.
    """
    model_dir = os.environ.get("NIX_INDEX_MODEL_DIR") or _positional(argv, 0)
    sha256sum = os.environ.get("NIX_INDEX_SHA256SUM") or _positional(argv, 1)
    lockfile = os.environ.get("NIX_INDEX_LOCKFILE") or _positional(argv, 3)
    if not model_dir or not sha256sum or not lockfile:
        console.error(usage, label=_LABEL)
    return (model_dir, sha256sum, lockfile)


def _positional(argv: Sequence[str], index: int) -> str:
    """Return ``argv[index]``, or ``""`` when the caller supplied no such argument."""
    return argv[index] if len(argv) > index else ""


def _platform() -> str:
    """Return this host as ``<machine>-<system>``, with ``arm64`` spelled ``aarch64``."""
    machine = host_platform.machine()
    if machine == "arm64":
        machine = "aarch64"
    return f"{machine}-{host_platform.system().lower()}"


def _pin(lockfile: Path, target: str) -> tuple[str, str]:
    """Return the pinned URL and hex digest for ``target``."""
    pinned = _pinned(_read(lockfile), target)
    url = _field(pinned, "url")
    sri = _field(pinned, "hash")
    if not url or not sri:
        console.error(f"lockfile missing {_SECTION} entry for {target}", label=_LABEL)
    digest = _decode(sri)
    if digest is None:
        console.error(f"lockfile hash '{sri}' is not a sha256 SRI string", label=_LABEL)
    return (url, digest.hex())


def _read(lockfile: Path) -> JSON:
    """Return the parsed lockfile, or report it as unreadable."""
    try:
        return jsonio.read(lockfile)
    except (OSError, ValueError) as error:
        console.error(f"could not read {lockfile}: {error}", label=_LABEL)


def _pinned(document: JSON, target: str) -> dict[str, JSON]:
    """Return the lockfile entry for ``target``, or an empty mapping."""
    registry = locks.object_of(document) or {}
    section = locks.object_of(registry.get(_SECTION)) or {}
    return locks.object_of(section.get(target)) or {}


def _field(entry: dict[str, JSON], key: str) -> str:
    """Return ``entry[key]`` when it is a string, or ``""``."""
    value = entry.get(key)
    return value if isinstance(value, str) else ""


def _decode(sri: str) -> bytes | None:
    """Return the digest a ``sha256-<base64>`` SRI string carries, or ``None``."""
    if not sri.startswith("sha256-"):
        return None
    try:
        return base64.b64decode(sri.removeprefix("sha256-"), validate=True)
    except ValueError:
        return None


def _download(url: str, want: str, sha256sum: str, database: Path, target: str) -> None:
    """Fetch ``url``, verify it against ``want``, and install it as ``database``."""
    console.say(f"downloading pinned nix-index database for {target}", label=_LABEL)
    descriptor, name = tempfile.mkstemp(prefix="nix-index.")
    os.close(descriptor)
    temporary = Path(name)
    try:
        completed = stream.run(
            ("curl", "-fsSL", url, "-o", str(temporary)),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
        )
        if not completed.ok:
            console.error(
                f"'curl -fsSL {url}' failed",
                label=_LABEL,
                code=max(completed.returncode, 1),
            )
        if _digest(sha256sum, temporary) != want:
            console.error(
                f"downloaded nix-index database hash mismatch for {target}",
                label=_LABEL,
            )
        shutil.copyfile(temporary, database)
        database.chmod(_FILE_MODE)
    finally:
        temporary.unlink(missing_ok=True)


def _digest(sha256sum: str, path: Path) -> str:
    """Return the hex SHA-256 ``sha256sum`` reports for ``path``."""
    completed = stream.run(
        (sha256sum, str(path)),
        display=stream.Display.LIVE,
        label=_LABEL,
        check=False,
        out=sys.stderr,
        err=sys.stderr,
    )
    fields = completed.stdout.split()
    if not completed.ok or not fields:
        console.error(
            f"'{sha256sum} {path}' produced no digest",
            label=_LABEL,
            code=max(completed.returncode, 1),
        )
    return fields[0]

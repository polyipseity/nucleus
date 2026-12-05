"""The ``health-check`` subcommand: disk, connectivity, secrets, logs, and the store.

Each check reports through the same F1 lines the shell printed, and a failure
ends the run with status 1 because the shell ran under ``set -e``.
"""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, process
from nucleus_apply import console, env, stream
from nucleus_apply.store import audit

"""Public API of this module."""
__all__ = ("run",)

"""The label every health line carries."""
_LABEL = "apply"

"""The two endpoints the connectivity check requires."""
_CONNECTIVITY_TARGETS = ("https://github.com", "https://cache.nixos.org")

"""The archive count and compression the log check rotates with."""
_ROTATE_MAX_FILES = "4"

"""The bash program that rotates one log file through the shared library."""
_ROTATE_PROGRAM = """_nuc_prefix=apply
. "$1"
shift
rotate_log_file "$@"
"""


def run(
    root: Path,
    *,
    min_free_bytes: int,
    secret_health: bool = True,
    log_health: bool = False,
    store_audit: bool = False,
) -> None:
    """Run every requested pre-flight check in the shell's order."""
    _check_disk_space(root, min_free_bytes)
    _check_connectivity()
    if secret_health:
        _check_secret_health(root)
    if log_health:
        _check_log_health(root)
    if store_audit and shutil.which("nix") is not None:
        audit(root)


def _check_disk_space(root: Path, min_free_bytes: int) -> None:
    """Report the repository filesystem free space against the floor, in KiB."""
    required = min_free_bytes // 1024
    listing = process.run(("df", "-Pk", str(root)), check=False)
    fields = listing.stdout.splitlines()[1].split() if listing.ok else []
    available = int(fields[3]) if len(fields) > 3 and fields[3].isdigit() else 0
    if available < required:
        console.error(
            "insufficient disk space at repo filesystem "
            f"({available or 0} KiB available, requires {required} KiB)."
        )


def _check_connectivity() -> None:
    """Require a successful HTTPS HEAD to both endpoints the rebuild fetches from."""
    for target in _CONNECTIVITY_TARGETS:
        reachable = process.run(
            ("curl", "-fsSI", "--max-time", "10", target), check=False
        )
        if not reachable.ok:
            console.error(f"connectivity check failed for {target}")


def _check_secret_health(root: Path) -> None:
    """Decrypt every per-user secret file with the identities this host has."""
    machine_key = env.machine_age_key_path(root)
    if machine_key.is_file():
        os.environ["SOPS_AGE_KEY_FILE"] = str(machine_key)
    secrets_dir = root / "src" / "secrets" / "users"
    if not secrets_dir.is_dir():
        return
    for secret in sorted(secrets_dir.glob("*.yml")):
        if not secret.is_file():
            continue
        decrypted = process.run(("sops", "-d", str(secret)), check=False)
        if not decrypted.ok:
            console.error(
                f"unable to decrypt secret file with current identities: {secret}"
            )


def _check_log_health(root: Path) -> None:
    """Warn about unwritable roots and oversized logs, and rotate what exceeds the cap."""
    failures = 0
    user_root = env.log_dir(root)
    system_root = env.system_log_dir(root)
    services = _services(root)
    schema = _schema(root)
    default_max = _default_max_size(schema)
    for directory in (user_root, system_root):
        if directory.is_dir():
            if not os.access(directory, os.W_OK):
                console.warn(f"log dir '{directory}' is not writable")
                failures += 1
        else:
            console.warn(f"log dir '{directory}' does not exist")
            failures += 1
    for name in sorted(key for key in services if not key.startswith("$")):
        entry = _object(services[name])
        if entry is None:
            continue
        settings = _object(entry.get("logging")) or {}
        capture = settings.get("capture")
        if capture == "none":
            continue
        max_size = _max_size(settings, default_max)
        sanitize = settings.get("sanitize")
        for directory, field in (
            (user_root, "user"),
            (system_root, "system"),
        ):
            for subdir in _subdirs(settings, field):
                failures += _scan(directory / subdir, max_size, sanitize is not False)
    if failures:
        console.error(f"log health checks failed ({failures} issue(s))")


def _scan(directory: Path, max_size: int, sanitize: bool) -> int:
    """Check every log in ``directory``, rotate the oversized, and count failures."""
    failures = 0
    if not directory.is_dir():
        return 0
    for log in sorted(directory.glob("*.log")):
        if not log.is_file():
            continue
        size = log.stat().st_size
        if size > max_size * 80 // 100:
            console.warn(
                f"'{log}' ({size} bytes) exceeds 80% of rotation max ({max_size} bytes)"
            )
        if size > max_size:
            console.notice(
                f"'{log}' ({size} bytes) exceeds maxSize ({max_size} bytes); "
                "rotating now"
            )
            _rotate(log, max_size)
        if sanitize and _has_control_characters(log):
            console.warn(f"'{log}' contains control characters despite sanitize=true")
            failures += 1
    return failures


def _rotate(log: Path, max_size: int) -> None:
    """Rotate ``log`` through ``rotate_log_file``, which other commands also use.

    WHY the shared library: ``nucleus-logs`` and the log-gc services rotate the
    same tree, and a second implementation would let the two disagree about
    archive names. The child inherits the apply label so its message reads the
    same as the shell's did.
    """
    library = env.repository_root() / "src" / "scripts" / "lib" / "lib.sh"
    completed = stream.forward(
        (
            "bash",
            "-c",
            _ROTATE_PROGRAM,
            "nucleus-apply-rotate",
            str(library),
            str(log),
            str(max_size),
            _ROTATE_MAX_FILES,
            "true",
        )
    )
    if completed.returncode != 0:
        raise console.ApplyError("", completed.returncode)


def _has_control_characters(log: Path) -> bool:
    """Return whether the first five lines hold a character that is neither printable nor space."""
    with log.open("r", encoding="utf-8", errors="replace") as handle:
        head = [handle.readline() for _ in range(5)]
    return any(
        not (character.isprintable() or character.isspace())
        for line in head
        for character in line
    )


def _services(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the service registry object."""
    return env.services_document(root)


def _schema(root: Path) -> Mapping[str, jsonio.JSON]:
    """Return the service registry schema object."""
    document = _object(jsonio.read(root / "src" / "modules" / "services.schema.json"))
    if document is None:
        raise console.ApplyError("the service schema is not a JSON object")
    return document


def _default_max_size(schema: Mapping[str, jsonio.JSON]) -> int:
    """Return the schema's default ``maxSize``, as the shell's jq lookup read it."""
    definitions = _object(schema.get("definitions"))
    if definitions is not None:
        entry = _object(definitions.get("loggingEntry"))
        if entry is not None:
            properties = _object(entry.get("properties"))
            if properties is not None:
                size = _object(properties.get("maxSize"))
                if size is not None:
                    default = size.get("default")
                    if isinstance(default, int):
                        return default
    return 10000000


def _max_size(settings: Mapping[str, jsonio.JSON], default: int) -> int:
    """Return one service's rotation cap, defaulting as the shell's jq filter did."""
    value = settings.get("maxSize")
    if isinstance(value, int):
        return value
    return default


def _subdirs(settings: Mapping[str, jsonio.JSON], field: str) -> tuple[str, ...]:
    """Return the registry's log subdirectories for one stream, keeping their order."""
    dirs = _object(settings.get("dirs"))
    if dirs is None:
        return ()
    names = dirs.get(field)
    if not isinstance(names, list):
        return ()
    return tuple(name for name in names if isinstance(name, str) and name)


def _object(value: jsonio.JSON) -> Mapping[str, jsonio.JSON] | None:
    """Return ``value`` as a string-keyed object, or ``None`` when it is not one."""
    if not isinstance(value, Mapping):
        return None
    # WHY the cast: narrowing the recursive `JSON` alias's `Mapping` member drops
    # its type arguments, so name the shape the `isinstance` above just proved.
    return cast("Mapping[str, jsonio.JSON]", value)

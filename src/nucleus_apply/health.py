"""The ``health-check`` subcommand: disk, connectivity, secrets, logs, and the store.

Each check reports through the F1 lines under the health label, and a failure
ends the run with status 1.
"""

import os
import platform
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, space, stream, sudo
from nucleus_apply import console, env
from nucleus_apply.store import audit
from nucleus_logs import console as logs_console
from nucleus_logs import rotation

"""Public API of this module."""
__all__ = ("run",)

"""The label every health line carries."""
_LABEL = "apply"

"""The label every health probe child carries."""
_STREAM_LABEL = "health"

"""The two endpoints the connectivity check requires."""
_CONNECTIVITY_TARGETS = ("https://github.com", "https://cache.nixos.org")

"""The archive count the log check rotates with."""
_ROTATE_MAX_FILES = 4


def run(
    root: Path,
    *,
    min_free_bytes: int,
    secret_health: bool = True,
    log_health: bool = False,
    store_audit: bool = False,
    report: stream.Report | None = None,
    stage: str = "health",
    sudo_prefix: Sequence[str] | None = None,
) -> None:
    """Run every requested pre-flight check in order."""
    _check_disk_space(root, min_free_bytes)
    _check_connectivity(report=report, stage=stage)
    if secret_health:
        _check_secret_health(root, report=report, stage=stage)
    if log_health:
        _check_log_health(root, report=report, stage=stage)
    if store_audit and shutil.which("nix") is not None:
        _run_store_audit(root, report=report, stage=stage, sudo_prefix=sudo_prefix)


def _run_store_audit(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "health",
    sudo_prefix: Sequence[str] | None = None,
) -> None:
    """Run the store audit with an immutable prefix, starting a session only standalone."""
    if sudo_prefix is not None:
        audit(root, sudo_prefix=sudo_prefix, report=report, stage=stage)
        return
    if platform.system() != "Darwin":
        audit(root, sudo_prefix=(), report=report, stage=stage)
        return
    try:
        session = sudo.SudoSession(interactive=sudo.is_interactive()).start(
            report=report, stage=stage
        )
    except sudo.SudoAuthError as cause:
        console.error(str(cause))
    try:
        audit(root, sudo_prefix=session.prefix, report=report, stage=stage)
    finally:
        session.stop()


def _check_disk_space(root: Path, min_free_bytes: int) -> None:
    """Require free bytes on the filesystem holding the Nix store."""
    if min_free_bytes == 0:
        console.say(
            "disk space check disabled (--min-free-bytes 0)", label=_STREAM_LABEL
        )
        return
    store = env.nix_store_path()
    selected = space.filesystem_path(root, system=str(store))
    try:
        free = shutil.disk_usage(selected).free
    except OSError as error:
        console.error(
            f"cannot determine free disk space for '{selected}': {error}",
            label=_STREAM_LABEL,
        )
    if free < min_free_bytes:
        console.error(
            f"insufficient disk space on '{selected}': {space.size_text(free)} free, "
            f"requires {space.size_text(min_free_bytes)}",
            label=_STREAM_LABEL,
        )
    console.say(
        f"disk space on '{selected}': {space.size_text(free)} free, "
        f"requires {space.size_text(min_free_bytes)}",
        label=_STREAM_LABEL,
    )


def _check_connectivity(
    *, report: stream.Report | None = None, stage: str = "health"
) -> None:
    """Require a successful HTTPS HEAD to both endpoints the rebuild fetches from."""
    for target in _CONNECTIVITY_TARGETS:
        reachable = stream.run(
            (
                "curl",
                "-fsSI",
                "--max-time",
                "10",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                target,
            ),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.BACKGROUND,
            label=_STREAM_LABEL,
            check=False,
            report=report,
            stage=stage,
        )
        code = reachable.stdout.strip()
        if not reachable.ok:
            suffix = f" (HTTP {code})" if code else ""
            console.error(
                f"connectivity check failed for {target}{suffix}",
                label=_STREAM_LABEL,
            )
        console.say(f"{target}: HTTP {code}", label=_STREAM_LABEL)


def _check_secret_health(
    root: Path, *, report: stream.Report | None = None, stage: str = "health"
) -> None:
    """Decrypt every per-user secret file with the identities this host has."""
    machine_key = env.machine_age_key_path(root)
    if machine_key.is_file():
        os.environ["SOPS_AGE_KEY_FILE"] = str(machine_key)
    secrets_dir = root / "src" / "secrets" / "users"
    if secrets_dir.is_dir():
        for secret in sorted(secrets_dir.glob("*.yml")):
            if not secret.is_file():
                continue
            decrypted = stream.run(
                ("sops", "-d", str(secret)),
                display=stream.Display.HIDDEN,
                reason=stream.HiddenReason.SECRET,
                label=_STREAM_LABEL,
                check=False,
                report=report,
                stage=stage,
            )
            if not decrypted.ok:
                console.error(
                    f"unable to decrypt secret file with current identities: {secret}",
                    label=_STREAM_LABEL,
                )
    console.say("secret health ok", label=_STREAM_LABEL)


def _check_log_health(
    root: Path, *, report: stream.Report | None = None, stage: str = "health"
) -> None:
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
                failures += _scan(
                    directory / subdir,
                    max_size,
                    sanitize is not False,
                    report=report,
                    stage=stage,
                )
    if failures:
        console.error(
            f"log health checks failed ({failures} issue(s))", label=_STREAM_LABEL
        )
    console.say("logs ok", label=_STREAM_LABEL)


def _scan(
    directory: Path,
    max_size: int,
    sanitize: bool,
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> int:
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
            _rotate(log, max_size, report=report, stage=stage)
        if sanitize and _has_control_characters(log):
            console.warn(f"'{log}' contains control characters despite sanitize=true")
            failures += 1
    return failures


def _rotate(
    log: Path,
    max_size: int,
    *,
    report: stream.Report | None = None,
    stage: str = "health",
) -> None:
    """Rotate ``log`` through the shared rotator, which other commands also use.

    WHY the shared rotator: ``nucleus logs`` and the log-gc services rotate the
    same tree, and a second implementation would let the two disagree about
    archive names. It takes this command's ``warn``, so those lines keep the
    apply label.
    """
    try:
        rotation.rotate_file(
            log,
            max_size=max_size,
            max_files=_ROTATE_MAX_FILES,
            compress=True,
            warn=console.warn,
            report=report,
            stage=stage,
        )
    except logs_console.LogsError as failure:
        console.error(str(failure))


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
    document = _object(
        jsonio.read(root / "src" / "nucleus_svc" / "services.schema.json")
    )
    if document is None:
        raise console.ApplyError("the service schema is not a JSON object")
    return document


def _default_max_size(schema: Mapping[str, jsonio.JSON]) -> int:
    """Return the schema's default ``maxSize``."""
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
    """Return one service's rotation cap, or ``default`` when unset."""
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

"""Log rotation and expiry, delegated to the logs app under each scope."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from nucleus.core import logs_settings, stream, sudo
from nucleus.core.command import command_argv
from nucleus_gc import console, context
from nucleus_gc.options import Options

"""Public API of this module."""
__all__ = ("rotate_and_expire",)

"""The fallback each logging default uses when absent or false."""
_FALLBACKS: Mapping[str, str] = {
    "compress": "true",
    "maxFiles": "4",
    "maxSize": str(logs_settings.ROTATION_MAX_SIZE),
}


def rotate_and_expire(
    root: Path,
    options: Options,
    *,
    sudo_prefix: Sequence[str],
) -> int:
    """Rotate and expire the USER and SYSTEM logs, returning the last failure."""
    services = root / "src" / "nucleus_svc" / "services.json"
    if not services.is_file():
        console.say("services.json not found, log rotation is a no-op")
        return 0
    max_size = options.log_max_size or _default(root, "maxSize")
    if max_size is None:
        return 1
    max_files = options.log_max_files or _default(root, "maxFiles")
    if max_files is None:
        return 1
    compress = options.log_compress or _default(root, "compress")
    if compress is None:
        return 1
    user_dir = context.log_dir(root)
    system_dir = context.system_log_dir(root)
    expiry = os.environ.get("NUCLEUS_LOG_EXPIRY") or "7d"
    status = _rotate(
        root, "user", max_size=max_size, max_files=max_files, compress=compress
    )
    status = _expire(root, "user", expiry=expiry) or status
    if not system_dir or system_dir == user_dir:
        return status
    if os.access(system_dir, os.W_OK):
        status = (
            _rotate(
                root,
                "system",
                max_size=max_size,
                max_files=max_files,
                compress=compress,
            )
            or status
        )
        status = _expire(root, "system", expiry=expiry) or status
        return status
    if context.is_root():
        console.warn(
            f"system log dir '{system_dir}' is not writable and sudo is unavailable, system log rotation is a no-op"
        )
        return status
    if not sudo_prefix:
        raise console.GcError(
            f"system log dir '{system_dir}' is not writable and no sudo session is active"
        )
    console.say(f"system log dir '{system_dir}' is not writable, retrying with sudo")
    escalated = _escalate(
        root,
        max_size=max_size,
        max_files=max_files,
        compress=compress,
        expiry=expiry,
        sudo_prefix=sudo_prefix,
    )
    return escalated or status


def _rotate(
    root: Path, scope: str, *, max_size: str, max_files: str, compress: str
) -> int:
    """Rotate one scope through the logs command, returning its status."""
    return context.child(
        command_argv(
            root / "src",
            "logs",
            "rotate",
            "--scope",
            scope,
            "--max-size",
            max_size,
            "--max-files",
            max_files,
            "--compress",
            compress,
        ),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def _expire(root: Path, scope: str, *, expiry: str) -> int:
    """Expire one scope through the logs command, returning its status."""
    return context.child(
        command_argv(
            root / "src", "logs", "expire", "--scope", scope, "--expiry", expiry
        ),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def _escalate(
    root: Path,
    *,
    max_size: str,
    max_files: str,
    compress: str,
    expiry: str,
    sudo_prefix: Sequence[str],
) -> int:
    """Rotate and expire the SYSTEM scope as root through the logs command."""
    return context.child(
        (
            *sudo_prefix,
            "env",
            f"{sudo.NONINTERACTIVE_ENV}=1",
            *command_argv(
                root / "src",
                "logs",
                "gc",
                "--scope",
                "system",
                "--max-size",
                max_size,
                "--max-files",
                max_files,
                "--compress",
                compress,
                "--expiry",
                expiry,
            ),
        ),
        display=stream.Display.LIVE,
        label="",
        check=False,
    ).returncode


def _default(root: Path, field: str) -> str | None:
    """Return the logging default for ``field``, or ``None`` when the schema cannot supply one.

    WHY the strict read: this step hands the value to the rotation children as the
    only threshold they get, so a built-in guess would rotate the operator's logs
    at a size no schema declares. The shared reader raises, and this step reports
    the error line and fails without abandoning the later steps.
    """
    try:
        return logs_settings.logging_default(
            root, field, _FALLBACKS[field], "gc", strict=True
        )
    except logs_settings.LoggingDefaultError as error:
        console.error_line(str(error))
        return None

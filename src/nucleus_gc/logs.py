"""Log rotation and expiry, delegated to the logs app under each scope."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, stream, sudo
from nucleus.core.command import command_argv
from nucleus_gc import console, context
from nucleus_gc.options import Options
from nucleus_logs import context as logs_context

"""Public API of this module."""
__all__ = ("rotate_and_expire",)

"""The schema location of the logging defaults."""
_LOGGING = ("definitions", "loggingEntry", "properties")

"""The fallback each logging default uses when absent or false."""
_FALLBACKS: Mapping[str, str] = {
    "compress": "true",
    "maxFiles": "4",
    "maxSize": str(logs_context.ROTATION_MAX_SIZE),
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
        console.say("services.json not found; skipping log rotation")
        return 0
    schema = root / "src" / "nucleus_svc" / "services.schema.json"
    max_size = options.log_max_size or _default(schema, "maxSize")
    max_files = options.log_max_files or _default(schema, "maxFiles")
    compress = options.log_compress or _default(schema, "compress")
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
            f"system log dir '{system_dir}' not writable and cannot escalate; skipping"
        )
        return status
    if not sudo_prefix:
        raise console.GcError(
            f"system log dir '{system_dir}' is not writable and no sudo session is active"
        )
    console.say(
        f"system log dir '{system_dir}' not writable by current user; "
        "escalating to root"
    )
    return (
        _escalate(
            root,
            max_size=max_size,
            max_files=max_files,
            compress=compress,
            expiry=expiry,
            sudo_prefix=sudo_prefix,
        )
        or status
    )


def _rotate(
    root: Path, scope: str, *, max_size: str, max_files: str, compress: str
) -> int:
    """Rotate one scope through the logs command, returning its status."""
    return stream.run(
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
        label="gc",
        check=False,
    ).returncode


def _expire(root: Path, scope: str, *, expiry: str) -> int:
    """Expire one scope through the logs command, returning its status."""
    return stream.run(
        command_argv(
            root / "src", "logs", "expire", "--scope", scope, "--expiry", expiry
        ),
        display=stream.Display.LIVE,
        label="gc",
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
    return stream.run(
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
        label="gc",
        check=False,
    ).returncode


def _default(schema: Path, field: str) -> str:
    """Return the logging default for ``field``, falling back when absent or false."""
    document = jsonio.read(schema)
    node: jsonio.JSON = document
    for key in (*_LOGGING, field, "default"):
        if not isinstance(node, Mapping):
            console.error(f"{schema}: no logging default for '{field}'")
        try:
            # WHY the cast: the recursive `JSON` alias loses its type arguments.
            node = cast("Mapping[str, jsonio.JSON]", node)[key]
        except KeyError:
            console.error(f"{schema}: no logging default for '{field}'")
    if node is None or node is False:
        return _FALLBACKS[field]
    if isinstance(node, bool):
        return "true"
    if isinstance(node, (int, str)):
        return str(node)
    console.error(f"{schema}: logging default '{field}' is not a scalar")

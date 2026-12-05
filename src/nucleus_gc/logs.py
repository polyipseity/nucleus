"""Log rotation and expiry, delegated to the logs app under each scope."""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus_gc import console, context, runner
from nucleus_gc.options import Options

"""Public API of this module."""
__all__ = ("rotate_and_expire",)

"""The schema location of the logging defaults the shell read with jq."""
_LOGGING = ("definitions", "loggingEntry", "properties")

"""The fallback each logging default carried after jq's ``//`` operator."""
_FALLBACKS: Mapping[str, str] = {
    "compress": "true",
    "maxFiles": "4",
    "maxSize": "10000000",
}


def rotate_and_expire(root: Path, options: Options) -> int:
    """Rotate and expire the USER and SYSTEM logs, returning the last failure."""
    services = root / "src" / "modules" / "services.json"
    if not services.is_file():
        console.say("services.json not found; skipping log rotation")
        return 0
    schema = root / "src" / "modules" / "services.schema.json"
    max_size = options.log_max_size or _default(schema, "maxSize")
    max_files = options.log_max_files or _default(schema, "maxFiles")
    compress = options.log_compress or _default(schema, "compress")
    user_dir = context.log_dir(root)
    system_dir = context.system_log_dir(root)
    expiry = os.environ.get("NUCLEUS_LOG_EXPIRY") or "7d"
    logs = os.environ.get("NUCLEUS_LOGS_BIN") or str(root / "scripts" / "logs.sh")
    status = _rotate(logs, "user", max_size, max_files, compress)
    status = _expire(logs, "user", expiry) or status
    if not system_dir or system_dir == user_dir:
        return status
    if os.access(system_dir, os.W_OK):
        status = _rotate(logs, "system", max_size, max_files, compress) or status
        status = _expire(logs, "system", expiry) or status
        return status
    if shutil.which("sudo") is not None and not context.is_root():
        console.say(
            f"system log dir '{system_dir}' not writable by current user; "
            "escalating to root"
        )
        return _escalate(root, expiry) or status
    console.warn(
        f"system log dir '{system_dir}' not writable and cannot escalate; skipping"
    )
    return status


def _rotate(logs: str, scope: str, max_size: str, max_files: str, compress: str) -> int:
    """Rotate one scope, returning the logs app's status."""
    return runner.forward(
        (
            logs,
            "rotate",
            "--scope",
            scope,
            "--max-size",
            max_size,
            "--max-files",
            max_files,
            "--compress",
            compress,
        )
    )


def _expire(logs: str, scope: str, expiry: str) -> int:
    """Expire one scope, returning the logs app's status."""
    return runner.forward((logs, "expire", "--scope", scope, "--expiry", expiry))


def _escalate(root: Path, expiry: str) -> int:
    """Run the system log rotation as root through the escalation helper."""
    return runner.forward(
        (
            "sudo",
            "env",
            f"NUCLEUS_REPO_ROOT={root}",
            f"NUCLEUS_LOG_EXPIRY={expiry}",
            f"NIX_CONFIG={os.environ.get('NIX_CONFIG', '')}",
            str(root / "src" / "scripts" / "services" / "log-gc.sh"),
            "system",
        )
    )


def _default(schema: Path, field: str) -> str:
    """Return the logging default for ``field``, as jq's ``//`` expression read it."""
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
        return "true" if node else "false"
    if isinstance(node, (int, str)):
        return str(node)
    console.error(f"{schema}: logging default '{field}' is not a scalar")

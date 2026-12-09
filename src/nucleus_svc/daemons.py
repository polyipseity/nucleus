"""The three daemons nucleus runs as a service process rather than a unit verb.

Each converts its supervisor's environment into the argv the vendor binary
expects, creating the state directories first. They exec-and-wait: the
supervisor owns restart and logging, so nothing here retries or reports.
"""

import os
from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus.core import process
from nucleus_cloud import main as cloud_main
from nucleus_svc import console, context

"""Public API of this module."""
__all__ = ("caddy", "jellyfin", "replica_sync", "run")

"""The Caddyfile an unset ``CADDYFILE_PATH`` leaves to caddy's own default."""
_JELLYFIN_STATE_DEFAULT = "/Users/Shared/Jellyfin"


def run(argv: Sequence[str]) -> int:
    """Dispatch on the leading daemon verb."""
    verbs = {"caddy": caddy, "jellyfin": jellyfin, "replica-sync": replica_sync}
    if not argv or argv[0] not in verbs:
        console.error_line(f"usage: nucleus-svc daemon {{{'|'.join(verbs)}}}")
        return 2
    return verbs[argv[0]](argv[1:])


def caddy(argv: Sequence[str]) -> int:
    """Run ``caddy run`` with its state under the managed root.

    ``XDG_CONFIG_HOME`` and ``XDG_DATA_HOME`` are redirected so the CA and the
    autosaved config land in the service root rather than in the operator's home.
    """
    root = context.user_root() / "caddy"
    config_dir = root / "config"
    data_dir = root / "data"
    for directory in (config_dir, data_dir):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ["XDG_CONFIG_HOME"] = str(config_dir)
    os.environ["XDG_DATA_HOME"] = str(data_dir)
    caddyfile = os.environ.get("CADDYFILE_PATH") or (argv[0] if argv else "")
    return _exec(("caddy", "run", "--config", caddyfile, "--adapter", "caddyfile"))


def jellyfin(argv: Sequence[str]) -> int:
    """Run the media server with its config, data, cache, and log dirs pointed."""
    state = Path(
        os.environ.get("JELLYFIN_STATE_ROOT")
        or (argv[0] if argv else _JELLYFIN_STATE_DEFAULT)
    )
    log_dir = Path(
        os.environ.get("JELLYFIN_LOG_DIR")
        or (argv[1] if len(argv) > 1 else context.log_dir() / "jellyfin")
    )
    binary = os.environ.get("JELLYFIN_BIN") or (
        argv[2] if len(argv) > 2 else "jellyfin"
    )
    config_dir = state / "config"
    data_dir = state / "data"
    cache_dir = state / "cache"
    for directory in (config_dir, data_dir, cache_dir, log_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return _exec(
        (
            binary,
            "--configdir",
            str(config_dir),
            "--datadir",
            str(data_dir),
            "--cachedir",
            str(cache_dir),
            "--logdir",
            str(log_dir),
        )
    )


def replica_sync(argv: Sequence[str]) -> int:
    """Run one scheduled replica sync through the cloud command.

    ``NUCLEUS_REPLICA_ID`` is required: a timer without it would sync every
    replica, which is not what a per-replica unit means.
    """
    replica_id = os.environ.get("NUCLEUS_REPLICA_ID")
    if not replica_id:
        console.error_line("NUCLEUS_REPLICA_ID is required for a replica sync")
        return 2
    os.environ["NUCLEUS_REPO_ROOT"] = str(context.repository_root())

    return cloud_main(
        Invocation(
            "cloud",
            (
                "sync",
                "--replica-id",
                replica_id,
                "--repo-root",
                os.environ["NUCLEUS_REPO_ROOT"],
            ),
            frozenset(),
            {},
        )
    )


def _exec(argv: tuple[str, ...]) -> int:
    """Run ``argv`` with the supervisor's streams and return its status."""
    try:
        return process.run(argv, check=False).returncode
    except OSError as error:
        console.error_line(f"{argv[0]} could not be started: {error}")
        return 1

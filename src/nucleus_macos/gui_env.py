"""Write the GUI launchd environment for the login agent and activation."""

import os
from collections.abc import Sequence
from pathlib import Path

from nucleus.core import stream
from nucleus_macos import _support

"""Public API of this module."""
__all__ = (
    "NAME",
    "PATH_NAME",
    "configure_user_path",
    "join_path",
    "run",
    "run_all_vars",
)

"""The activation step name."""
NAME = "macos-set-gui-env"

"""The variable the whole step exists to compose."""
PATH_NAME = "PATH"

"""The system file that names the live checkout."""
_REPO_ROOT_FILE = Path("/Library/Application Support/nucleus/repo-root")

"""The launchd per-user configuration the persistent PATH is written to."""
_LAUNCHCTL_CONFIG = Path("/private/var/db/com.apple.xpc.launchd/config/user.plist")


def join_path(prepend: str, append: str, managed: str, current: str) -> str:
    """Drop managed entries from ``current``, then join the non-empty fragments."""
    managed_set = set(filter(None, managed.split(":")))
    cleaned = [part for part in current.split(":") if part and part not in managed_set]
    fragments = [prepend, ":".join(cleaned), append]
    return ":".join(fragment for fragment in fragments if fragment)


def run_all_vars(block: str) -> None:
    """Evaluate the generated ``launchctl setenv`` block through ``/bin/bash``."""
    if not block:
        return
    completed = stream.run(
        ("/bin/bash", "-c", block),
        display=stream.Display.LIVE,
        label="gui-env",
        check=False,
    )
    if completed.returncode != 0:
        _support.fail(
            NAME, f"failed to apply GUI environment: {completed.stderr.strip()}"
        )


def set_repo_root(launchctl: str) -> None:
    """Publish the live checkout path from the authoritative system file."""
    if not _REPO_ROOT_FILE.is_file():
        return
    value = _REPO_ROOT_FILE.read_text(encoding="utf-8").splitlines()
    if value and value[0].startswith("/"):
        _support.run((launchctl, "setenv", "NUCLEUS_REPO_ROOT", value[0]))


def configure_user_path(launchctl: str, desired: str) -> None:
    """Write the persistent LaunchServices PATH, asking for a reboot when it changes.

    WHY no sudo here: activation runs as root, which is the identity the write
    needs, and the login agent passes no path so it never reaches this code.
    """
    if _user_config_path() == desired:
        _support.say(NAME, "user PATH already up-to-date.")
        return
    _support.say(NAME, "updating user PATH, current differs from desired")
    completed = _support.run((launchctl, "config", "user", "path", desired))
    if completed.returncode != 0:
        _support.fail(NAME, "failed to update user PATH.")
    _support.say(NAME, "user PATH updated via launchctl config user path.")
    _support.say(NAME, "REBOOT REQUIRED for .app bundles to inherit the new PATH.")


def run(argv: Sequence[str]) -> int:
    """Apply the environment from the environment-first CLI contract."""
    prepend, append, managed, block, launchctl, config_path = _arguments(argv)
    _support.run(
        (
            launchctl,
            "setenv",
            PATH_NAME,
            join_path(prepend, append, managed, _current_path(launchctl)),
        )
    )
    run_all_vars(block)
    set_repo_root(launchctl)
    if config_path is not None:
        configure_user_path(launchctl, config_path)
    return 0


def _current_path(launchctl: str) -> str:
    """Return the launchd PATH, falling back to this process's PATH before login.

    WHY the fallback: the login agent can run before any ``launchctl setenv``,
    where launchd has no value to return and the inherited PATH is the truth.
    """
    completed = _support.capture((launchctl, "getenv", PATH_NAME), label=NAME)
    value = completed.stdout.strip()
    if completed.returncode == 0 and value:
        return value
    return os.environ.get("PATH", "")


def _user_config_path() -> str:
    """Return the persistent PATH launchd currently records, if any."""
    completed = _support.capture(
        (
            _support.PLISTBUDDY,
            "-c",
            "Print PathEnvironmentVariable",
            str(_LAUNCHCTL_CONFIG),
        ),
        label=NAME,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def _arguments(
    argv: Sequence[str],
) -> tuple[str, str, str, str, str, str | None]:
    """Resolve the values from the environment first, then argv."""
    if len(argv) == 4:
        fallback: tuple[str, ...] = tuple(argv)
        config_path: str | None = None
    elif len(argv) == 5:
        fallback = tuple(argv)
        config_path = argv[4]
    elif not argv:
        fallback = ("", "", "", "")
        config_path = None
    else:
        _support.fail(
            NAME,
            "usage: macos-set-gui-env <prepend> <append> <managed> <vars> "
            "[launchctl config path]",
        )
    return (
        os.environ.get("GUI_ENV_PREPEND_PATH") or fallback[0],
        os.environ.get("GUI_ENV_APPEND_PATH") or fallback[1],
        os.environ.get("GUI_ENV_DEDUP_SET_HOME") or fallback[2],
        os.environ.get("GUI_ENV_MACOS_ALL_VARS") or fallback[3],
        os.environ.get("GUI_ENV_LAUNCHCTL") or "/bin/launchctl",
        config_path,
    )

"""Write the GUI launchd environment for the login agent and activation."""

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from nucleus_macos import _support

"""Public API of this module."""
__all__ = ("NAME", "PATH_NAME", "join_path", "run", "run_all_vars")

"""The activation step name."""
NAME = "macos-set-gui-env"

"""The variable the whole step exists to compose."""
PATH_NAME = "PATH"

"""The system file that names the live checkout."""
_REPO_ROOT_FILE = Path("/Library/Application Support/nucleus/repo-root")


def join_path(prepend: str, append: str, managed: str, current: str) -> str:
    """Drop managed entries from ``current``, then join the non-empty fragments."""
    managed_set = set(filter(None, managed.split(":")))
    cleaned = [part for part in current.split(":") if part and part not in managed_set]
    fragments = [prepend, ":".join(cleaned), append]
    return ":".join(fragment for fragment in fragments if fragment)


def run_all_vars(block: str) -> None:
    """Evaluate the generated ``launchctl setenv`` block exactly as the shell did."""
    if not block:
        return
    completed = subprocess.run(
        ["/bin/bash", "-c", block], capture_output=True, text=True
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


def run(argv: Sequence[str]) -> int:
    """Apply the environment from the environment-first CLI contract."""
    prepend, append, managed, block, launchctl = _arguments(argv)
    current = os.environ.get("PATH", "")
    _support.run(
        (launchctl, "setenv", PATH_NAME, join_path(prepend, append, managed, current))
    )
    run_all_vars(block)
    set_repo_root(launchctl)
    return 0


def _arguments(argv: Sequence[str]) -> tuple[str, str, str, str, str]:
    """Resolve the four values from the environment first, then argv."""
    if len(argv) == 4:
        fallback = argv
    elif not argv:
        fallback = ("", "", "", "")
    else:
        _support.fail(
            NAME, "usage: macos-set-gui-env <prepend> <append> <managed> <vars>"
        )
    return (
        os.environ.get("GUI_ENV_PREPEND_PATH") or fallback[0],
        os.environ.get("GUI_ENV_APPEND_PATH") or fallback[1],
        os.environ.get("GUI_ENV_DEDUP_SET_HOME") or fallback[2],
        os.environ.get("GUI_ENV_MACOS_ALL_VARS") or fallback[3],
        os.environ.get("GUI_ENV_LAUNCHCTL") or "/bin/launchctl",
    )

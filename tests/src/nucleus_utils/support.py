"""Helpers the ``nucleus utils`` suites share across the three hosts."""

from pathlib import Path
from types import ModuleType

import pytest

from nucleus import Invocation
from nucleus_utils import cli as utils_cli

"""Public API of this module."""
__all__ = ("invoke_hermes_restore", "invoke_utils", "point_home", "run_utils")


def point_home(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """Point ``Path.home`` and the XDG directories at ``home`` on this host.

    WHY both home variables: POSIX expands ``~`` from ``HOME``, while ``ntpath``
    reads ``USERPROFILE`` first, so a suite that set only ``HOME`` redirected
    nothing on the Windows runner and every verb read the real profile.

    WHY the XDG directories too: a verb resolves its config directory through
    ``XDG_CONFIG_HOME`` or ``XDG_DATA_HOME`` before falling back to the home, and
    the macOS and Linux runners export ``XDG_CONFIG_HOME``, so a suite that pinned
    only the home wrote into the runner's real profile.
    """
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))


"""The top-level ``nucleus utils`` command each helper module belongs to."""
_UTILS_COMMANDS: dict[str, str] = {
    "agents": "agents",
    "artifacts": "artifacts",
    "clipboard": "copy-to-clipboard",
    "completions": "install-zsh-completions",
    "configs": "configs",
    "dev_repos": "dev-repos",
    "editors": "editors",
    "harness": "harness",
    "hermes": "hermes-backup",
    "metadata": "strip-metadata",
    "output": "output",
    "pdf": "optimize-pdf",
    "secrets": "secrets",
    "shell": "shell",
    "skills": "skills",
    "symlinks": "symlinks",
    "user_config": "user-config",
    "wallpapers": "wallpaper",
}


def run_utils(args: tuple[str, ...]) -> int:
    """Run one ``nucleus utils`` invocation through the real dispatcher."""
    return utils_cli.main(Invocation("utils", args, frozenset(), {}))


def invoke_hermes_restore(args: tuple[str, ...]) -> int:
    """Run the hermes-restore verb through the dispatcher."""
    return run_utils(("hermes-restore", *args))


def invoke_utils(module: ModuleType, args: tuple[str, ...]) -> int:
    """Run a utils helper module's old argument tuple through the dispatcher."""
    name = module.__name__.rsplit(".", 1)[-1]
    if name == "secret_verify":
        return run_utils(("secrets", "verify", *args))
    command = _UTILS_COMMANDS[name]
    return run_utils((command, *args))

"""Two small provisioning steps: the dev root and the prek hooks.

The dev-root step creates ``~/dev``, mirroring the macOS and NixOS activations.
The prek step runs ``prek install`` in a repository that declares ``prek.toml``.

The prek step keeps its hard error: a repository that opted into prek must not
silently lose its hooks, so a missing executable fails rather than skipping.
"""

import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import identity, output
from nucleus.core.output import Level
from nucleus_logs import activity

"""Public API of this module."""
__all__ = ("SetupError", "dev_directory", "prek_hook")

"""The command the dev-root step reports under."""
_DEV_COMMAND = "provision-devdirectory"

"""The display command the git hook installation step reports under."""
_GIT_HOOK_COMMAND = identity.GIT_HOOKS.name

"""The integration whose plain activity log receives the installation outcome."""
_GIT_HOOK_INTEGRATION = "git-hook-installation"

"""The repository marker that opts a checkout into prek."""
_PREK_CONFIG = "prek.toml"


class SetupError(RuntimeError):
    """A required input is missing and the step must fail."""


@dataclass(frozen=True, slots=True)
class _Result:
    """What one program invocation answered."""

    ok: bool
    """Whether it exited zero."""

    returncode: int
    """The exit code, kept for the thrown message."""


def dev_directory(home: Path, *, enabled: bool) -> Path | None:
    """Create ``home/dev``, answering the path or ``None`` when it already existed.

    A disabled step reports and touches nothing.
    """
    if not enabled:
        _report(_DEV_COMMAND, "disabled, skipping")
        return None
    path = home / "dev"
    if path.is_dir():
        _report(_DEV_COMMAND, f"{path} already exists, skipping")
        return None
    path.mkdir(parents=True, exist_ok=True)
    _report(_DEV_COMMAND, f"created {path}")
    return path


def prek_hook(
    repository: str | Path,
    *,
    executable: str | Path | None = None,
    exists: Callable[[str | Path], bool],
    run: Callable[[str, tuple[str, ...], str | Path], _Result],
) -> bool:
    """Install the prek hooks for ``repository``, answering whether it opted in.

    ``exists`` answers whether a path is a directory or file, and ``run`` takes a
    program, its arguments, and the working directory. Both are injected so tests
    do not spawn a child.

    Raises:
        SetupError: When the repository is absent, when prek cannot be resolved,
            or when ``prek install`` fails.
    """
    if not exists(repository):
        raise SetupError(f"repository root not found: {repository}")
    config = Path(repository) / _PREK_CONFIG
    if not exists(config):
        return False
    resolved = _resolve(executable, exists)
    if resolved is None:
        raise SetupError(
            "prek executable not found, cannot install the Git hooks declared by "
            f"{config}"
        )
    result = run(resolved, ("install", "--quiet"), repository)
    if not result.ok:
        raise SetupError(f"prek install failed with exit code {result.returncode}")
    message = f"installed the Git hooks declared by {config}"
    activity.append_plain(_GIT_HOOK_INTEGRATION, "notice", message)
    _report(_GIT_HOOK_COMMAND, message)
    return True


def _resolve(
    executable: str | Path | None, exists: Callable[[str | Path], bool]
) -> str | None:
    """Return the prek program, probing the two names in order."""
    if executable is not None and str(executable).strip():
        return str(executable).strip()
    for name in ("prek.exe", "prek"):
        found = _which(name)
        if found is not None and exists(found):
            return found
    return None


def _which(name: str) -> str | None:
    """Return the first ``name`` on PATH, mirroring shell resolution."""
    return shutil.which(name)


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

"""Shared helpers for the ported NixOS activation steps.

Every step lives in its own module and exposes ``run(argv) -> int``. Nix calls
the package with ``python -m nucleus_nixos <module>``, so this file owns the
process runner, the F1 output grammar, and the repo-root resolution the shell
steps used to share through ``lib.sh``.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NoReturn

"""Public API of this module."""
__all__ = (
    "DEFAULT_REPO_ROOT_FILE",
    "ActivationError",
    "entry",
    "error",
    "fail",
    "notice",
    "repo_environment",
    "repo_root",
    "require_executable",
    "run",
    "say",
    "warn",
)

"""The SYSTEM root file that names the live checkout on Linux."""
DEFAULT_REPO_ROOT_FILE = Path("/var/lib/nucleus/repo-root")

"""The label the repo-root resolver reports under."""
_REPO_ROOT_LABEL = "repo-root"


class ActivationError(Exception):
    """A step failure that ``entry`` turns into exit status 1."""


def run(
    argv: Sequence[str], env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` without a shell and return its captured result."""
    return subprocess.run(list(argv), capture_output=True, text=True, env=env)


def repo_environment(root: Path) -> dict[str, str]:
    """Return the environment with ``NUCLEUS_REPO_ROOT`` exported for a CLI."""
    return {**os.environ, "NUCLEUS_REPO_ROOT": str(root)}


def require_executable(label: str, value: str) -> str:
    """Return ``value`` when it names an executable file, else fail in one line.

    WHY up front: an absent or non-executable interpreter otherwise escapes
    ``subprocess.run`` as an ``OSError`` traceback instead of an F1 error line.
    """
    path = Path(value)
    if not path.is_file():
        fail(label, f"interpreter '{value}' is not a file.")
    if not os.access(path, os.X_OK):
        fail(label, f"interpreter '{value}' is not executable.")
    return value


def entry(main: Callable[[Sequence[str]], int], argv: Sequence[str]) -> int:
    """Run a step's ``main`` and turn its reported failure into status 1."""
    try:
        return main(argv)
    except ActivationError:
        return 1


def say(label: str, message: str) -> None:
    """Write one stdout line in the prefix form ``lib.sh`` used."""
    print(f"{label}: {message}")


def notice(label: str, message: str) -> None:
    """Write one stdout notice line in the prefix form ``lib.sh`` used."""
    print(f"{label}: notice: {message}")


def warn(label: str, message: str) -> None:
    """Write one stderr warning line in the prefix form ``lib.sh`` used."""
    print(f"{label}: warning: {message}", file=sys.stderr)


def error(label: str, message: str) -> None:
    """Write one stderr error line in the prefix form ``lib.sh`` used."""
    print(f"{label}: error: {message}", file=sys.stderr)


def fail(label: str, message: str) -> NoReturn:
    """Report ``message`` and end the step with a failure."""
    error(label, message)
    raise ActivationError(message)


def _store_path(value: str) -> bool:
    """Report whether ``value`` is a Nix store snapshot."""
    return value.startswith("/nix/store/")


def _live_root(value: str) -> Path | None:
    """Return ``value`` as a physical path when it names a live checkout."""
    if _store_path(value):
        warn(
            _REPO_ROOT_LABEL,
            f"points to Nix store path ({value}); ignoring -- use the system "
            "repo-root file instead",
        )
        return None
    if not value.startswith("/"):
        return None
    root = Path(value)
    if not (root / "src/flake.nix").is_file():
        return None
    return root.resolve()


def _configured_root(value: str) -> Path | None:
    """Return an explicitly configured directory, refusing a store snapshot."""
    if _store_path(value):
        warn(
            _REPO_ROOT_LABEL,
            f"points to Nix store path ({value}); ignoring -- use the system "
            "repo-root file instead",
        )
        return None
    return Path(value).resolve()


def _system_root() -> Path | None:
    """Return the checkout named by the SYSTEM repo-root file, if any."""
    override = os.environ.get("NUCLEUS_REPO_ROOT_SYSTEM_FILE")
    source = Path(override) if override else DEFAULT_REPO_ROOT_FILE
    if not source.is_file():
        return None
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError:
        # WHY: an unreadable SYSTEM file is the same as an absent one here; the
        # remaining arms still get their chance and a miss reports one error.
        return None
    first, _separator, _rest = raw.partition("\n")
    return _live_root(first)


def _walk_up() -> Path | None:
    """Return the checkout above the package directory, if one is there."""
    base = Path(__file__).resolve().parent
    for offset in ("..", "../..", "../../.."):
        candidate = (base / offset).resolve()
        if (candidate / "src/flake.nix").is_file():
            return candidate
    return None


def _git_root() -> Path | None:
    """Return the checkout git reports, if git is available and names one."""
    if shutil.which("git") is None:
        return None
    completed = run(("git", "rev-parse", "--show-toplevel"))
    if completed.returncode != 0:
        return None
    return _live_root(completed.stdout.strip())


def repo_root() -> Path | None:
    """Resolve the live nucleus checkout, or report why none was found.

    Resolution order matches ``derive_repo_root`` in ``src/scripts/lib/lib.sh``:
    ``NUCLEUS_REPO_ROOT``, the SYSTEM repo-root file, a walk up from the bundle,
    then ``git rev-parse``. Every arm rejects a Nix store snapshot, which would
    deploy symlinks into a read-only tree.
    """
    configured = os.environ.get("NUCLEUS_REPO_ROOT")
    if configured and Path(configured).is_dir():
        root = _configured_root(configured)
        if root is not None:
            return root
    for candidate in (_system_root(), _walk_up(), _git_root()):
        if candidate is not None:
            return candidate
    error(
        _REPO_ROOT_LABEL,
        "cannot determine nucleus repository root. Set NUCLEUS_REPO_ROOT or "
        "run from within the nucleus repo",
    )
    return None

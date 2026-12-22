"""The run state both step commands prepare the same way.

A run builds one scratch directory and one ``NIX_CONFIG`` for every step, and
each child inherits this process's environment with the checkout named. The two
commands prepare different file lists, but these three pieces were byte for byte
the same in both, so they live here instead of in each command.
"""

import os
from pathlib import Path

from nucleus.core import nixconf

"""Public API of this module."""
__all__ = ("environment", "nix_config", "wave")


def wave(run_dir: Path) -> Path:
    """Create and return the run's scratch directory under ``run_dir``."""
    directory = run_dir / "wave"
    directory.mkdir()
    return directory


def nix_config(inherited: str | None) -> str:
    """Return the config that keeps inherited settings and adds the required ones."""
    return nixconf.nix_config(inherited)


def environment(repo_root: Path) -> dict[str, str]:
    """Return this process's environment with the run's root set, as a prepared list sees it."""
    environment = dict(os.environ)
    environment["NUCLEUS_REPO_ROOT"] = str(repo_root)
    return environment

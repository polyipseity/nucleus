"""Install the repository-local Git hooks a checkout opts into with ``prek.toml``.

The apply already holds the repo root, so the whole step is a manifest probe, a
``prek`` lookup, and one child.
"""

import shutil
from pathlib import Path

from nucleus.core import stream
from nucleus_apply import console

"""Public API of this module."""
__all__ = ("install_hooks",)

"""The label every line from this step carries."""
_LABEL = "prek"


def install_hooks(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
) -> None:
    """Install the hooks of the checkout at ``root``.

    A checkout without ``prek.toml`` did not opt in, so nothing runs. A host
    without ``prek`` warns and skips, because a checkout that opted in must not
    lose its hooks silently; a failing ``prek install`` is an error.

    Raises:
        ApplyError: When ``prek install`` fails.
    """
    if not (root / "prek.toml").is_file():
        return
    executable = shutil.which("prek")
    if executable is None:
        console.warn(
            f"prek binary not found; skipping hook installation for {root}",
            label=_LABEL,
        )
        return
    completed = stream.run(
        (executable, "install", "--quiet"),
        display=stream.Display.LIVE,
        label=_LABEL,
        cwd=root,
        check=False,
        report=report,
        stage=stage,
    )
    if not completed.ok:
        console.error(f"failed to install hooks in {root}", label=_LABEL)

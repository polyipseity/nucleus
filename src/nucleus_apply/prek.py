"""Install the repository-local Git hooks a checkout opts into with ``prek.toml``.

The apply already holds the repo root, so the whole step is a manifest probe, a
``prek`` lookup, and one child.
"""

import shutil
from pathlib import Path

from nucleus.core import identity, stream
from nucleus.core.progress import Progress
from nucleus_apply import console
from nucleus_logs import activity

"""Public API of this module."""
__all__ = ("install_hooks",)

"""The display label every line from this step carries."""
_LABEL = identity.GIT_HOOKS.name

"""The integration whose plain activity log receives outcome diagnostics."""
_INTEGRATION = "git-hook-installation"


def install_hooks(
    root: Path,
    *,
    report: stream.Report | None = None,
    stage: str = "post-apply",
    progress: Progress | None = None,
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
        message = f"prek binary not found; skipping hook installation for {root}"
        activity.append_plain(_INTEGRATION, "warning", message)
        console.warn(message, label=_LABEL)
        return
    completed = stream.run(
        (executable, "install", "--quiet"),
        display=stream.Display.LIVE,
        label=_LABEL,
        cwd=root,
        check=False,
        report=report,
        stage=stage,
        progress=progress,
    )
    if not completed.ok:
        message = f"failed to install hooks in {root}"
        activity.append_plain(_INTEGRATION, "error", message)
        console.error(message, label=_LABEL)

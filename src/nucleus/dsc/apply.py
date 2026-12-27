"""Apply a DSC v3 document after substituting its wallpaper and root tokens.

The document may carry a wallpaper token and a repository-root token, which are
replaced in a temporary copy so the source on disk stays untouched.
"""

import os
import sys
import tempfile
from pathlib import Path

from nucleus.core import output, stream
from nucleus.core.output import Level
from nucleus.dsc import document, engine

"""Public API of this module."""
__all__ = (
    "REPO_ROOT_TOKEN",
    "WALLPAPER_TOKEN",
    "ApplyError",
    "apply_configuration",
)

"""The token a DSC file carries where the wallpaper belongs."""
WALLPAPER_TOKEN = "__NUCLEUS_ACTIVE_WALLPAPER__"

"""The token a DSC file carries inside a PowerShell single-quoted literal for the checkout root."""
REPO_ROOT_TOKEN = "__NUCLEUS_REPO_ROOT__"

"""The command name the DSC step reports under."""
_DSC_COMMAND = "dsc"


class ApplyError(RuntimeError):
    """A DSC document apply could not complete."""


def apply_configuration(
    config_path: Path,
    *,
    wallpaper_path: str = "",
    existing_wallpaper: str = "",
    repo_root: str = "",
    temp_dir: Path | None = None,
    fallback_wallpaper: Path | None = None,
    run: bool = True,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> Path:
    """Apply ``config_path``, returning the file the DSC engine was handed.

    The wallpaper resolves as the given path, then the registry value, then the
    pictures directory. ``repo_root`` replaces the root token, with its single
    quotes doubled so the value stays one PowerShell single-quoted literal.
    ``run`` false performs the substitution and returns the copy without
    invoking the engine, which is how the copy is inspected off Windows.
    """
    if not config_path.is_file():
        raise FileNotFoundError(f"WinGet DSC configuration not found: {config_path}")
    content = config_path.read_text()
    if REPO_ROOT_TOKEN in content and not repo_root:
        raise ApplyError(
            f"DSC document '{config_path}' carries {REPO_ROOT_TOKEN} but no "
            "repository root was given"
        )
    resolved = config_path
    if WALLPAPER_TOKEN in content or REPO_ROOT_TOKEN in content:
        substituted = content
        if WALLPAPER_TOKEN in substituted:
            effective = (
                wallpaper_path
                or existing_wallpaper
                or str(fallback_wallpaper or Path.home() / "Pictures" / "wallpapers")
            )
            substituted = substituted.replace(WALLPAPER_TOKEN, effective)
        if REPO_ROOT_TOKEN in substituted:
            # WHY doubled quotes: the token sits between single quotes in the
            # document's PowerShell action, so the embedded path must stay a
            # valid literal even when a directory name contains an apostrophe.
            substituted = substituted.replace(
                REPO_ROOT_TOKEN, repo_root.replace("'", "''")
            )
        # WHY a temporary copy rather than an edit: the DSC file is tracked, so
        # applying must not dirty the working tree.
        descriptor, name = tempfile.mkstemp(
            prefix="winget-config-", suffix=".yml", dir=temp_dir
        )
        # WHY close first: the descriptor ``mkstemp`` returns owns the file, and
        # writing through the path keeps this one call rather than two.
        os.close(descriptor)
        Path(name).write_text(substituted)
        resolved = Path(name)
    _report(_DSC_COMMAND, f"Applying DSC v3 document: {resolved}")
    try:
        document.load(resolved)
    except document.DocumentError as error:
        raise ApplyError(
            f"DSC document invalid for '{config_path}': {error}"
        ) from error
    if not run:
        return resolved
    try:
        engine.run_config(engine.Verb.SET, resolved, report=report, stage=stage)
    except engine.DscEngineError as error:
        raise ApplyError(f"DSC apply failed for '{config_path}': {error}") from error
    return resolved


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

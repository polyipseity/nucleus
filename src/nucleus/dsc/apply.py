"""Apply a DSC v3 document after substituting its wallpaper token.

The document may carry a wallpaper token, which is replaced in a temporary copy
so the source on disk stays untouched.
"""

import os
import sys
import tempfile
from pathlib import Path

from nucleus.core import output
from nucleus.core.output import Level
from nucleus.dsc import document, engine

"""Public API of this module."""
__all__ = ("WALLPAPER_TOKEN", "ApplyError", "apply_configuration")

"""The token a DSC file carries where the wallpaper belongs."""
WALLPAPER_TOKEN = "__NUCLEUS_ACTIVE_WALLPAPER__"

"""The command name the DSC step reports under."""
_DSC_COMMAND = "dsc"


class ApplyError(RuntimeError):
    """A DSC document apply could not complete."""


def apply_configuration(
    config_path: Path,
    *,
    wallpaper_path: str = "",
    existing_wallpaper: str = "",
    temp_dir: Path | None = None,
    fallback_wallpaper: Path | None = None,
    run: bool = True,
) -> Path:
    """Apply ``config_path``, returning the file the DSC engine was handed.

    The wallpaper resolves as the given path, then the registry value, then the
    pictures directory. ``run`` false performs the substitution and returns the
    copy without invoking the engine, which is how the copy is inspected off
    Windows.
    """
    if not config_path.is_file():
        raise FileNotFoundError(f"WinGet DSC configuration not found: {config_path}")
    content = config_path.read_text()
    resolved = config_path
    if WALLPAPER_TOKEN in content:
        effective = (
            wallpaper_path
            or existing_wallpaper
            or str(fallback_wallpaper or Path.home() / "Pictures" / "wallpapers")
        )
        # WHY a temporary copy rather than an edit: the DSC file is tracked, so
        # applying must not dirty the working tree.
        descriptor, name = tempfile.mkstemp(
            prefix="winget-config-", suffix=".yml", dir=temp_dir
        )
        # WHY close first: the descriptor ``mkstemp`` returns owns the file, and
        # writing through the path keeps this one call rather than two.
        os.close(descriptor)
        Path(name).write_text(content.replace(WALLPAPER_TOKEN, effective))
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
        engine.run_config(engine.Verb.SET, resolved)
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

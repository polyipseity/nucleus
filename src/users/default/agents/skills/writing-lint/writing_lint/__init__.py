"""Public API for deterministic writing checks."""

from pathlib import Path
from typing import Any

from .cli import run_files
from .config import WritingLintError, load_config
from .metrics import require_corpus
from .rules import analyze_source

"""Public API of this module."""
__all__ = (
    "WritingLintError",
    "check_corpus",
    "lint_paths",
    "lint_text",
    "load_config",
)


def check_corpus() -> None:
    """Fail fast when the local cmudict corpus is missing."""
    require_corpus()


def lint_text(
    text: str,
    extension: str = ".md",
    profile: str = "general",
    config: dict[str, Any] | None = None,
    path: str = "<text>",
    bands_path: Path | None = None,
) -> dict[str, Any]:
    """Check one string and return its result and findings."""
    result, findings = analyze_source(
        text, extension, path, profile, config, bands_path
    )
    return {
        "findings": findings,
        "results": [result],
    }


def lint_paths(
    paths: list[str],
    profile: str = "general",
    config: dict[str, Any] | None = None,
    bands_path: Path | None = None,
) -> dict[str, Any]:
    """Check named files and return the files-mode result."""
    effective = load_config() if config is None else config
    return run_files([str(path) for path in paths], profile, effective, bands_path)

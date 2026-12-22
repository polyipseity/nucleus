"""Readability band loading, schema validation, and metric direction."""

import json
from pathlib import Path
from typing import Any

import jsonschema

from .config import WritingLintError

"""Public API of this module."""
__all__ = (
    "BANDS_PATH",
    "BAND_PROFILES",
    "METRICS",
    "PACKAGE_ROOT",
    "SCHEMA_PATH",
    "load_bands",
    "load_directions",
    "load_document",
)

"""Package root directory containing the shipped data files."""
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
"""Path to the shipped readability bands document."""
BANDS_PATH = PACKAGE_ROOT / "bands.json"
"""Path to the bands JSON schema."""
SCHEMA_PATH = PACKAGE_ROOT / "bands.schema.json"
"""Names of the supported readability band profiles."""
BAND_PROFILES = ("commit-message", "general", "technical-docs")
"""Names of the readability metrics in report order."""
METRICS = ("ari", "cli", "dale_chall", "flesch", "fk", "fog", "smog")


def load_document(path: Path | None = None) -> dict[str, Any]:
    """Load and schema-validate the bands document."""
    source = BANDS_PATH if path is None else Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WritingLintError(f"cannot read bands {source}: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("profiles"), dict):
        raise WritingLintError(f"bands {source} must be an object with profiles")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(document),
        key=lambda error: list(error.path),
    )
    if errors:
        details = "; ".join(
            f"{'/'.join(str(part) for part in error.path) or 'bands'}: {error.message}"
            for error in errors
        )
        raise WritingLintError(f"invalid bands: {details}")
    return document


def load_bands(path: Path | None = None) -> dict[str, Any]:
    """Return the thresholds for each named profile."""
    return load_document(path)["profiles"]


def load_directions(path: Path | None = None) -> dict[str, bool]:
    """Return whether each metric improves when its value falls."""
    directions = load_document(path)["directions"]
    return {name: directions[name] == "below" for name in METRICS}

"""Readability band loading, schema validation, and metric direction."""

import json
from pathlib import Path
from typing import Any

import jsonschema

from .config import WritingLintError

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
BANDS_PATH = PACKAGE_ROOT / "bands.json"
SCHEMA_PATH = PACKAGE_ROOT / "bands.schema.json"
BAND_PROFILES = ("commit-message", "general", "technical-docs")
METRICS = ("ari", "cli", "dale_chall", "flesch", "fk", "fog", "smog")


def load_document(path: Path | None = None) -> dict[str, Any]:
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

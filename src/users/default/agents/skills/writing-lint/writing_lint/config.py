"""Config loading, validation, migration, and default-config merging."""

import json
from pathlib import Path
from typing import Any

import jsonschema

"""Public API of this module."""
__all__ = (
    "CONFIG_RELATIVE_PATH",
    "CURRENT_CONFIG_VERSION",
    "DEFAULT_CONFIG_PATH",
    "PACKAGE_ROOT",
    "SCHEMA_PATH",
    "WritingLintError",
    "load_config",
    "load_defaults",
    "merge_config",
    "migrate_config",
    "read_config",
    "validate_config",
)

"""Current writing-lint configuration schema version."""
CURRENT_CONFIG_VERSION = 1
"""Repository-relative path to the per-repo configuration."""
CONFIG_RELATIVE_PATH = Path(".agents/skills/writing-lint/config.json")
"""Package root directory containing the shipped config files."""
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
"""Path to the configuration JSON schema."""
SCHEMA_PATH = PACKAGE_ROOT / "config.schema.json"
"""Path to the shipped default configuration."""
DEFAULT_CONFIG_PATH = PACKAGE_ROOT / "config.default.json"


class WritingLintError(Exception):
    """A user-correctable failure in the writing-lint CLI."""


def read_config(path: Path) -> dict[str, Any]:
    """Read and parse one configuration file."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WritingLintError(f"cannot read config {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise WritingLintError(f"config {path} must be a JSON object")
    return config


def validate_config(config: dict[str, Any]) -> None:
    """Validate a configuration object against the JSON schema."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(config), key=lambda error: list(error.path))
    if errors:
        details = "; ".join(
            f"{'/'.join(str(part) for part in error.path) or 'config'}: {error.message}"
            for error in errors
        )
        raise WritingLintError(f"invalid config: {details}")


def migrate_config(config: dict[str, Any]) -> dict[str, Any]:
    """Migrate an unversioned or version 0 config to the current version."""
    version = config.get("version")
    # WHY the exact type check: bool compares equal to 0, but false is not version 0.
    if version is None or (type(version) is int and version == 0):
        migrated = {key: value for key, value in config.items() if key != "version"}
        migrated["version"] = CURRENT_CONFIG_VERSION
        validate_config(migrated)
        return migrated
    validate_config(config)
    return dict(config)


def load_defaults() -> dict[str, Any]:
    """Return the shipped defaults, which make an unconfigured repo checkable."""
    defaults = read_config(DEFAULT_CONFIG_PATH)
    validate_config(defaults)
    return defaults


def merge_config(defaults: dict[str, Any], local: dict[str, Any]) -> dict[str, Any]:
    """Overlay repo settings on the defaults, keeping unmentioned rule entries."""
    merged = dict(defaults)
    for key, value in local.items():
        if key == "rules" and isinstance(value, dict):
            rules = dict(defaults.get("rules", {}))
            for name, options in value.items():
                entry = dict(rules.get(name, {}))
                entry.update(options)
                rules[name] = entry
            merged["rules"] = rules
        else:
            merged[key] = value
    return merged


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Return the effective config for a repository, or the shipped defaults."""
    defaults = load_defaults()
    config_path = CONFIG_RELATIVE_PATH if path is None else Path(path)
    if not config_path.exists():
        if config_path == CONFIG_RELATIVE_PATH:
            return defaults
        raise WritingLintError(f"cannot read config {config_path}: missing")
    return merge_config(defaults, migrate_config(read_config(config_path)))

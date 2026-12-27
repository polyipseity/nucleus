"""The ``list`` subcommand: report the models the manifest declares.

The command reads only the manifest, never live ``ollama`` state, so it works
offline and stays cheap enough for scripts to call often.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_ai import console, document

"""Public API of this module."""
__all__ = ("Options", "run")

"""The dash separator under the all-profile table."""
_WIDE_RULE = 60

"""The dash separator under the one-profile heading."""
_NARROW_RULE = 50


@dataclass(frozen=True, slots=True)
class Options:
    """The ``list`` flags, with the defaults."""

    profile: str = ""
    as_json: bool = False


def run(parsed: Parsed, *, manifest: Path) -> int:
    """Run one list pass and return its exit code."""
    options = Options(
        profile=core_cli.value(parsed, "profile") if "profile" in parsed.values else "",
        as_json=core_cli.flag(parsed, "json"),
    )
    if not manifest.is_file():
        raise console.AiError(f"models manifest not found at {manifest}")
    models = document.read_models(manifest)
    if options.as_json:
        sys.stdout.write(document.compact(_document(models, options.profile)))
        return 0
    if options.profile:
        _write_profile(models, options.profile)
        return 0
    _write_table(models)
    return 0


def _document(models: document.Models, profile: str) -> JSON:
    """Return the compact JSON document for this selection."""
    if profile:
        declared = models.get(profile)
        return {
            "profile": profile,
            "models": None if declared is None else list(declared),
        }
    return {
        "profiles": [
            {"profile": name, "models": list(declared)}
            for name, declared in models.profiles
        ]
    }


def _write_table(models: document.Models) -> None:
    """Print the profile table, one row per profile with its models joined."""
    lines = [
        f"{'Profile':<12} {'Models'}",
        "-" * _WIDE_RULE,
    ]
    lines.extend(
        f"{name:<12} {', '.join(declared)}" for name, declared in models.profiles
    )
    sys.stdout.write("\n".join(lines) + "\n")


def _write_profile(models: document.Models, profile: str) -> None:
    """Print one profile's models under its heading."""
    declared = models.get(profile)
    if declared is None:
        raise console.AiError(f"profile '{profile}' is not declared in the manifest")
    lines = [f"Profile: {profile}", "-" * _NARROW_RULE]
    lines.extend(f"  {model}" for model in declared)
    sys.stdout.write("\n".join(lines) + "\n")

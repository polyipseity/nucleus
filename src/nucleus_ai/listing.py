"""The ``list`` subcommand: report the models the manifest declares.

The shell read only the manifest, never live ``ollama`` state, so the command
works offline and stays cheap enough for scripts to call often.
"""

import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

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
    """The ``list`` flags, with the shell's defaults."""

    profile: str = ""
    as_json: bool = False


def run(arguments: Sequence[str], *, manifest: Path) -> int:
    """Run one list pass and return its exit code."""
    options = _parse(arguments)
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


def _parse(arguments: Sequence[str]) -> Options:
    """Return the options ``arguments`` name, refusing what the shell refused."""
    options = Options()
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in ("--profile", "--ai-profile"):
            if index + 1 >= len(arguments):
                raise console.AiError(f"{token} requires a value")
            index += 1
            options = replace(options, profile=arguments[index])
        elif token == "--json":
            options = replace(options, as_json=True)
        else:
            raise console.AiError(f"list: unsupported argument '{token}'", usage=True)
        index += 1
    return options


def _document(models: document.Models, profile: str) -> JSON:
    """Return the JSON document ``jq -c`` printed for this selection."""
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

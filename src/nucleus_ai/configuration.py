"""The ``config`` subcommand: report the resolved defaults the other commands use.

A reader sees exactly which host, endpoint, and timings this checkout resolves,
plus the model count each profile declares.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_ai import console, context, document

"""Public API of this module."""
__all__ = ("run",)

"""The version of the JSON configuration document."""
_VERSION = 1

"""The dash separator under the profile table."""
_RULE = 40


@dataclass(frozen=True, slots=True)
class Options:
    """The ``config`` flags, with the defaults."""

    as_json: bool = False


def run(
    parsed: Parsed,
    *,
    manifest: Path,
    environment: context.Environment,
) -> int:
    """Run one config pass and return its exit code."""
    options = Options(as_json=core_cli.flag(parsed, "json"))
    models = document.read_models(manifest)
    if options.as_json:
        sys.stdout.write(document.pretty(_document(models, environment)))
        return 0
    _write_text(models, environment)
    return 0


def _document(models: document.Models, environment: context.Environment) -> JSON:
    """Return the versioned JSON configuration document."""
    return {
        "version": _VERSION,
        "host": environment.host,
        "profiles": [
            {"profile": name, "count": len(declared)}
            for name, declared in models.profiles
        ],
        "env": {
            "OLLAMA_HOST": environment.ollama_host,
            "AI_SYNC_TIMEOUT": environment.timeout_text,
            "AI_SYNC_POLL": environment.poll_text,
            "AI_SYNC_PROFILE": environment.sync_profile,
        },
    }


def _write_text(models: document.Models, environment: context.Environment) -> None:
    """Print the resolved values and the per-profile model counts."""
    console.say(f"host: {environment.host}")
    console.say(f"ollama host: {environment.ollama_host}")
    console.say(f"sync timeout: {environment.timeout_text}s")
    console.say(f"sync poll: {environment.poll_text}s")
    if environment.sync_profile:
        console.say(f"sync profile override: {environment.sync_profile}")
    lines = [
        "",
        f"{'Profile':<12} {'Model Count'}",
        "-" * _RULE,
    ]
    lines.extend(f"{name:<12} {len(declared)}" for name, declared in models.profiles)
    sys.stdout.write("\n".join(lines) + "\n")

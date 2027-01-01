"""The ``status`` subcommand: report the client, the server, and the sync gap.

The status separates "binary missing" from "server not responding" so a failed
sync is diagnosable at a glance, and versions the JSON document for consumers.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core.cli import Parsed
from nucleus.core.jsonio import JSON
from nucleus_ai import console, context, document, ollama

"""Public API of this module."""
__all__ = ("run",)

"""The version of the JSON status document."""
_VERSION = 1


@dataclass(frozen=True, slots=True)
class Options:
    """The ``status`` flags, with the defaults."""

    as_json: bool = False


def run(parsed: Parsed, *, manifest: Path, environment: context.Environment) -> int:
    """Run one status pass and return its exit code."""
    options = Options(as_json=core_cli.flag(parsed, "json"))
    available = ollama.available()
    responding = available and ollama.responding(environment)
    desired = 0
    installed = 0
    if responding:
        declared = document.read_models(manifest).get(environment.host)
        desired = 0 if declared is None else len(declared)
        installed = len(ollama.installed(environment))

    if options.as_json:
        sys.stdout.write(
            document.pretty(
                _document(environment, available, responding, desired, installed)
            )
        )
        return 0
    _write_text(environment, available, responding, desired, installed)
    return 0


def _document(
    environment: context.Environment,
    available: bool,
    responding: bool,
    desired: int,
    installed: int,
) -> JSON:
    """Return the versioned JSON status document, adding counts when the server answers."""
    status: dict[str, JSON] = {
        "version": _VERSION,
        "host": environment.host,
        "ollama": {"available": available, "responding": responding},
    }
    if responding:
        status["manifest"] = {
            "desiredModels": desired,
            "installedModels": installed,
        }
    return status


def _write_text(
    environment: context.Environment,
    available: bool,
    responding: bool,
    desired: int,
    installed: int,
) -> None:
    """Print the human-readable status lines."""
    console.say(f"host: {environment.host}")
    if available:
        console.say("ollama: available")
    else:
        console.say("ollama: not available, binary not found")
        return
    if not responding:
        console.say("ollama server: not responding")
        return
    console.say("ollama server: responding")
    console.say(f"desired models for {environment.host} profile: {desired}")
    console.say(f"installed models: {installed}")
    if installed < desired:
        console.warn("some models not yet installed — run 'nucleus ai sync'")
    elif installed > desired:
        console.warn("orphan models detected — run 'nucleus ai sync' to clean up")
    else:
        console.say("model sync: up to date")

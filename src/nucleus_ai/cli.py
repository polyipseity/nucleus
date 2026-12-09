"""The ``nucleus ai`` entry point: dispatch, the usage text, and the exit code.

The shell entry point owned all of this. The subcommands now live in their own
modules, and this one keeps the flag grammar, the output, and the exit statuses
that ``scripts/ai.sh`` and every caller of it observe.
"""

import sys
from collections.abc import Sequence

from nucleus import Invocation
from nucleus.core import repo
from nucleus_ai import (
    configuration,
    console,
    context,
    endpoint,
    listing,
    status,
    sync,
)

"""Public API of this module."""
__all__ = ("main",)

"""The usage text, byte-identical to the text the shell entry point printed."""
_USAGE = """usage: nucleus ai sync|list|status|endpoint|config [options]
  sync                              Pull models and remove orphans.
  list                              List AI models by profile.
  status                            Show AI service and model sync status.
  endpoint                          Show AI service endpoints.
  config                            Show effective AI configuration.

  Options:
    --json                          Machine-readable JSON output.
    -h|--help                       Show usage.

  sync options:
    --dry-run                       Print planned actions without executing them.
    --gc-only                       Skip pulls, only remove orphans.
    --no-gc-only                    Re-enable pulls (default; cancels --gc-only).
    --ollama-profile <name>         Override profile selection (MacBook|NixOS|Windows).
    --ai-profile <name>             Alias for --ollama-profile.
    --json                          Machine-readable JSON output.

  list options:
    --profile <name>                Filter to a specific profile.
    --ai-profile <name>             Alias for --profile.

  status options:
    --json                          Machine-readable JSON output.
"""


def main(invocation: Invocation) -> int:
    """Run ``nucleus ai`` and return its exit code, never raising for a caller mistake."""
    try:
        return _dispatch(invocation.args)
    except console.AiError as error:
        if not error.reported:
            console.error_line(str(error))
        if error.usage:
            sys.stderr.write(_USAGE)
        return error.code
    except repo.RepositoryError as error:
        console.error_line(str(error))
        return 1
    except KeyboardInterrupt:
        # WHY: an interrupted run stops the command like the shell's own SIGINT
        # would, and reports the conventional status.
        return 130


def _dispatch(arguments: Sequence[str]) -> int:
    """Route the leading subcommand word, the usage request, or the unknown word."""
    action = arguments[0] if arguments else "help"
    if action in ("-h", "--help", "help"):
        sys.stdout.write(_USAGE)
        return 0
    rest = arguments[1:]
    settings = context.paths()
    match action:
        case "sync":
            return sync.run(
                rest, settings=settings, environment=context.environment(settings)
            )
        case "list":
            return listing.run(rest, manifest=settings.manifest)
        case "status":
            return status.run(
                rest,
                manifest=settings.manifest,
                environment=context.environment(settings),
            )
        case "endpoint":
            return endpoint.run(rest, registry=settings.services)
        case "config":
            return configuration.run(
                rest,
                manifest=settings.manifest,
                environment=context.environment(settings),
            )
        case _:
            raise console.AiError(f"unsupported subcommand '{action}'", usage=True)

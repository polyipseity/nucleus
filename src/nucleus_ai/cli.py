"""The ``nucleus ai`` entry point: declarative grammar, dispatch, and exit codes."""

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core import repo
from nucleus.core.cli import CommandSpec, Option, Parsed, Subcommand
from nucleus_ai import configuration, console, context, endpoint, listing, status, sync

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")


def _json_option(*, help_text: str) -> Option:
    """Return the shared machine-readable output option."""
    return Option(
        long="--json",
        short=None,
        dest="json",
        takes_value=False,
        help=help_text,
    )


"""The ``--json`` option: Machine-readable JSON output."""
_JSON = _json_option(help_text="Machine-readable JSON output.")

"""The declarative grammar of ``nucleus ai``."""
COMMAND_SPEC = CommandSpec(
    name="ai",
    summary="Manage AI models and endpoints.",
    description="Manage AI models and endpoints.",
    options=(
        Option(
            long="--help",
            short="-h",
            dest="help",
            takes_value=False,
            help="Show help.",
        ),
        _JSON,
    ),
    subcommands=(
        Subcommand(
            name="sync",
            summary="Pull models and remove orphans.",
            handler="sync",
            options=(
                Option(
                    long="--dry-run",
                    short=None,
                    dest="dry_run",
                    takes_value=False,
                    help="Print planned actions without executing them.",
                ),
                Option(
                    long="--gc-only",
                    short=None,
                    dest="gc_only",
                    takes_value=False,
                    help="Skip pulls and only remove orphans.",
                ),
                Option(
                    long="--no-gc-only",
                    short=None,
                    dest="gc_only",
                    takes_value=False,
                    negates="gc_only",
                    help="Re-enable pulls (default; cancels --gc-only).",
                ),
                Option(
                    long="--ollama-profile",
                    short=None,
                    dest="profile",
                    takes_value=True,
                    help="Override profile selection (MacBook|NixOS|Windows).",
                    metavar="NAME",
                ),
                _JSON,
            ),
        ),
        Subcommand(
            name="list",
            summary="List AI models by profile.",
            handler="list",
            options=(
                Option(
                    long="--profile",
                    short=None,
                    dest="profile",
                    takes_value=True,
                    help="Filter to a specific profile.",
                    metavar="NAME",
                    value_source="profiles",
                ),
                _JSON,
            ),
        ),
        Subcommand(
            name="status",
            summary="Show AI service and model sync status.",
            handler="status",
            options=(_JSON,),
        ),
        Subcommand(
            name="endpoint",
            summary="Show AI service endpoints.",
            handler="endpoint",
            options=(_JSON,),
        ),
        Subcommand(
            name="config",
            summary="Show effective AI configuration.",
            handler="config",
            options=(_JSON,),
        ),
    ),
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus ai`` and return its exit code."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            return _dispatch(parsed)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.AiError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code
    except repo.RepositoryError as error:
        console.error_line(str(error))
        return 1
    except KeyboardInterrupt:
        # WHY: an interrupted run stops the command and reports the conventional
        # SIGINT status.
        return 130


def _dispatch(parsed: Parsed) -> int:
    """Dispatch the parsed subcommand to its module."""
    if not parsed.command:
        raise core_cli.UsageError(
            "missing action (sync, list, status, endpoint, config)",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    action = parsed.command[0]
    settings = context.paths()
    environment = context.environment(settings)
    match action:
        case "sync":
            return sync.run(parsed, settings=settings, environment=environment)
        case "list":
            return listing.run(parsed, manifest=settings.manifest)
        case "status":
            return status.run(
                parsed, manifest=settings.manifest, environment=environment
            )
        case "endpoint":
            return endpoint.run(parsed, registry=settings.services)
        case "config":
            return configuration.run(
                parsed,
                manifest=settings.manifest,
                environment=environment,
            )
        case other:
            # WHY: the parser accepts only the declared subcommands, so this
            # guards dispatch/spec drift instead of parsing caller input.
            raise RuntimeError(f"unexpected ai subcommand {other!r}")

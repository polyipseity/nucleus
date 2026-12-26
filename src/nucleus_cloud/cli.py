"""The ``nucleus cloud`` entry point: dispatch, the list surface, and the exit code."""

from pathlib import Path

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus.core.cli import CommandSpec, Option, Parsed, Positional, Subcommand
from nucleus_cloud import (
    console,
    context,
    directories,
    registry,
    reset,
    setup,
    status,
    sync,
)

"""Public API of this module."""
__all__ = ("COMMAND_SPEC", "main")

"""The ``--help`` option: Show help."""
_HELP_OPTION = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)

"""The ``--list-replicas`` option: Print configured replica ids, one per line."""
_LIST_REPLICAS = Option(
    long="--list-replicas",
    short=None,
    dest="list_replicas",
    takes_value=False,
    help="Print configured replica ids, one per line.",
)

"""The ``--repo-root`` option: Repo checkout used to find src/users/."""
_REPO_ROOT = Option(
    long="--repo-root",
    short=None,
    dest="repo_root",
    takes_value=True,
    help="Repo checkout used to find src/users/.",
    metavar="PATH",
    value_type="path",
)

"""The ``--replica-id`` option: Target only the replica with the given id."""
_REPLICA_ID = Option(
    long="--replica-id",
    short=None,
    dest="replica_id",
    takes_value=True,
    help="Target only the replica with the given id.",
    metavar="ID",
    value_source="replicas",
)

"""The ``--dry-run`` option: Print planned commands instead of executing them."""
_DRY_RUN = Option(
    long="--dry-run",
    short=None,
    dest="dry_run",
    takes_value=False,
    help="Print planned commands instead of executing them.",
)

"""Options shared by every cloud subcommand."""
_SUBCOMMON = (_LIST_REPLICAS,)

"""The declarative grammar of ``nucleus cloud``."""
COMMAND_SPEC = CommandSpec(
    name="cloud",
    summary="Manage cloud mounts and replica sync.",
    description=(
        "Manage cloud mounts and replica sync through rclone and the platform "
        "mount manager."
    ),
    options=(_LIST_REPLICAS, _REPO_ROOT, _HELP_OPTION),
    subcommands=(
        Subcommand(
            name="setup",
            summary=(
                "Verify/create rclone remotes, validate credentials, sync display "
                "names, and optionally run nucleus apply."
            ),
            handler="setup",
            options=(
                Option(
                    long="--apply",
                    short=None,
                    dest="apply",
                    takes_value=False,
                    help="Run nucleus apply to converge cloud mount services.",
                ),
                Option(
                    long="--no-apply",
                    short=None,
                    dest="apply",
                    takes_value=False,
                    negates="apply",
                    help="Skip nucleus apply.",
                ),
                *_SUBCOMMON,
            ),
        ),
        Subcommand(
            name="reset",
            summary="Remove local replica data and rclone cache (local-only).",
            handler="reset",
            options=(
                Option(
                    long="--dry-run",
                    short=None,
                    dest="dry_run",
                    takes_value=False,
                    help="Print planned removals instead of executing them.",
                ),
                Option(
                    long="--replica-id",
                    short=None,
                    dest="replica_id",
                    takes_value=True,
                    help="Reset only the replica with the given id.",
                    metavar="ID",
                    value_source="replicas",
                ),
                _REPO_ROOT,
                *_SUBCOMMON,
            ),
        ),
        Subcommand(
            name="sync",
            summary="Pull-only replica sync (remote -> local).",
            handler="sync",
            options=(
                Option(
                    long="--dry-run",
                    short=None,
                    dest="dry_run",
                    takes_value=False,
                    help="Print planned sync commands instead of executing them.",
                ),
                Option(
                    long="--replica-id",
                    short=None,
                    dest="replica_id",
                    takes_value=True,
                    help="Sync only the replica with the given id.",
                    metavar="ID",
                    value_source="replicas",
                ),
                _REPO_ROOT,
                *_SUBCOMMON,
            ),
        ),
        Subcommand(
            name="status",
            summary=(
                "Show up/down per mount from the platform mount table, with the "
                "last 20 lines of each mount's log."
            ),
            handler="status",
            options=(
                Option(
                    long="--json",
                    short=None,
                    dest="json",
                    takes_value=False,
                    help="Machine-readable JSON output.",
                ),
                *_SUBCOMMON,
            ),
        ),
        Subcommand(
            name="restart",
            summary=(
                "Stop the rclone process for each mount; the platform manager "
                "remounts it within 30 seconds."
            ),
            handler="restart",
            options=_SUBCOMMON,
        ),
        Subcommand(
            name="provision-directories",
            summary=(
                "Create each enabled mount and replica directory and link iCloud "
                "replicas to native CloudDocs storage."
            ),
            handler="provision-directories",
            positionals=(
                Positional(
                    name="mounts-json", required=True, help="Enabled mounts JSON."
                ),
                Positional(
                    name="replicas-json", required=True, help="Enabled replicas JSON."
                ),
                Positional(
                    name="svc-command",
                    required=True,
                    variadic=True,
                    help="The nucleus svc argv to query for blocked mounts.",
                ),
            ),
            options=_SUBCOMMON,
        ),
    ),
)


def main(invocation: Invocation) -> int:
    """Run ``nucleus cloud`` and return its exit code."""
    try:
        try:
            parsed = core_cli.parse_invocation(COMMAND_SPEC, invocation)
            if not parsed.help:
                _validate(parsed)
            if parsed.help:
                return core_cli.write_help(COMMAND_SPEC, parsed.command)
            return _dispatch(parsed)
        except core_cli.UsageError as error:
            return core_cli.fail_usage(COMMAND_SPEC, error)
    except console.CloudError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _validate(parsed: Parsed) -> None:
    """Reject empty values for options that require a non-empty argument."""
    for dest, message in (
        ("repo_root", "--repo-root requires a non-empty value"),
        ("replica_id", "--replica-id requires a value"),
    ):
        if dest not in parsed.values:
            continue
        value = core_cli.value(parsed, dest)
        if not value:
            raise core_cli.UsageError(
                message, core_cli.render_usage(COMMAND_SPEC, command=parsed.command)
            )
    if parsed.command == ("provision-directories",):
        mounts = core_cli.value(parsed, "mounts-json")
        replicas = core_cli.value(parsed, "replicas-json")
        svc = core_cli.values(parsed, "svc-command")
        if not mounts or not replicas or not svc or any(not item for item in svc):
            raise core_cli.UsageError(
                "provision-directories needs non-empty <mounts-json> "
                "<replicas-json> <svc-command>...",
                core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
            )


def _dispatch(parsed: Parsed) -> int:
    """Route the list flag or the named subcommand."""
    if core_cli.flag(parsed, "list_replicas"):
        return _list_replicas(parsed)
    if not parsed.command:
        raise core_cli.UsageError(
            "missing action (setup, reset, provision-directories, sync, status, restart)",
            core_cli.render_usage(COMMAND_SPEC, command=parsed.command),
        )
    match parsed.command:
        case ("setup",):
            return setup.run(parsed)
        case ("reset",):
            return reset.run(parsed)
        case ("provision-directories",):
            return _provision_directories(parsed)
        case ("sync",):
            return sync.run(parsed)
        case ("status",):
            return status.run(parsed)
        case ("restart",):
            return status.restart()
        case _:
            raise RuntimeError(f"unexpected cloud command {' '.join(parsed.command)}")


def _provision_directories(parsed: Parsed) -> int:
    """Create each mount and replica directory from the two documents Nix builds.

    The trailing ``<svc-command>...`` is the ``nucleus svc`` argv the caller owns;
    this step asks it which mounts a previous attempt left blocked, and never
    looks a command up on PATH.
    """
    mounts = directories.parse(core_cli.value(parsed, "mounts-json"), "mounts")
    replicas = directories.parse(core_cli.value(parsed, "replicas-json"), "replicas")
    directories.provision(
        Path.home(), mounts, replicas, core_cli.values(parsed, "svc-command")
    )
    return 0


def _list_replicas(parsed: Parsed) -> int:
    """Print the configured replica ids for completions and scripting."""
    repo_root = (
        Path(core_cli.value(parsed, "repo_root"))
        if "repo_root" in parsed.values
        else context.repository_root()
    )
    document = registry.load(repo_root)
    primary = document.get("primaryUser")
    if not isinstance(primary, str) or not primary:
        return 0
    found: set[str] = set()
    for item in registry.replicas(document, primary):
        entry = context.object_of(item)
        if entry is None:
            continue
        identifier = entry.get("id")
        if identifier is None or identifier is False:
            continue
        text = str(identifier)
        if text:
            found.add(text)
    for identifier in sorted(found):
        print(identifier)
    return 0

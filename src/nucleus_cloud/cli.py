"""The ``nucleus cloud`` entry point: dispatch, the list surface, and the exit code.

The shell dispatched on its first argument and honoured ``--list-replicas``
anywhere on the line, because completions probe that flag next to a subcommand.
Both survive here: the flag wins over the action, and ``help``, ``-h`` and
``--help`` all print the usage and exit 0.
"""

from collections.abc import Sequence
from pathlib import Path

from nucleus import Invocation
from nucleus_cloud import (
    console,
    context,
    directories,
    registry,
    reset,
    setup,
    status,
    sync,
    usage,
)

"""Public API of this module."""
__all__ = ("main",)


def main(invocation: Invocation) -> int:
    """Run ``nucleus cloud`` and return its exit code."""
    try:
        return _run(invocation)
    except console.CloudError as error:
        if not error.reported:
            console.error_line(str(error))
        return error.code


def _run(invocation: Invocation) -> int:
    """Route the list flag, the usage request, or the named subcommand."""
    arguments = invocation.args
    if "--list-replicas" in arguments or "list-replicas" in invocation.flags:
        return _list_replicas(arguments)
    action = arguments[0] if arguments else "help"
    if action in ("-h", "--help", "help"):
        usage.write()
        return 0
    rest = arguments[1:]
    match action:
        case "setup":
            return setup.run(rest)
        case "reset":
            return reset.run(rest)
        case "provision-directories":
            return _provision_directories(rest)
        case "sync":
            return sync.run(rest)
        case "status":
            return status.run(rest)
        case "restart":
            return status.restart(rest)
        case _:
            console.error(f"unsupported subcommand '{action}'", show_usage=True)


def _provision_directories(arguments: Sequence[str]) -> int:
    """Create each mount and replica directory from the two documents Nix builds.

    The trailing ``<svc-command>...`` is the ``nucleus svc`` argv the caller owns;
    this step asks it which mounts a previous attempt left blocked, and never
    looks a command up on PATH.
    """
    if arguments and arguments[0] in ("-h", "--help"):
        usage.write()
        return 0
    if len(arguments) < 2 or not arguments[0] or not arguments[1]:
        console.error(
            "provision-directories needs <mounts-json> <replicas-json> "
            "<svc-command>...",
            show_usage=True,
        )
    mounts = directories.parse(arguments[0], "mounts")
    replicas = directories.parse(arguments[1], "replicas")
    directories.provision(Path.home(), mounts, replicas, arguments[2:])
    return 0


def _list_replicas(arguments: Sequence[str]) -> int:
    """Print the configured replica ids for completions and scripting."""
    root = _repository_root(arguments)
    document = registry.load(root)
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


def _repository_root(arguments: Sequence[str]) -> Path:
    """Return the ``--repo-root`` value on the line, or the recorded checkout.

    Both spellings ``sync`` and ``reset`` accept are honoured here too, because
    ``--list-replicas`` can arrive beside either of them. The last flag wins, and
    a flag with no value is a caller mistake rather than a silent fallback to the
    recorded checkout.
    """
    value = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--repo-root":
            index += 1
            if index >= len(arguments) or not arguments[index]:
                console.error("--repo-root requires a value")
            value = arguments[index]
        elif token.startswith("--repo-root="):
            value = token.removeprefix("--repo-root=")
            if not value:
                console.error("--repo-root requires a non-empty value")
        index += 1
    return Path(value) if value else context.repository_root()

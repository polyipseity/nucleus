"""The ``nucleus logs`` flag grammar, parsed per command group.

Options are parsed per group, exactly as the shell parsed them, so an option a
group does not act on is refused instead of being silently accepted.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from nucleus_logs import console

"""Public API of this module."""
__all__ = ("Options", "control", "label", "named", "scope_only")


@dataclass(frozen=True, slots=True)
class Options:
    """Every flag any group can set, with the shell's defaults."""

    name: str = ""
    scope: str = "user"
    as_json: bool = False
    dry_run: bool = False
    since: str = ""
    kind: str = ""
    harness: str = ""
    lines: str = "10"
    max_size: str = ""
    max_files: str = ""
    compress: str = ""
    expiry: str = ""
    label_id: str = ""
    label_verdict: str = ""
    note: str = ""
    label_log: str = ""


def named(action: str, arguments: Sequence[str], *, scope: str) -> Options:
    """Return the options of ``append``, ``show`` or ``tail``, which each name one log."""
    as_json = False
    dry_run = False
    since = ""
    kind = ""
    harness = ""
    lines = "10"
    name = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--json":
            as_json = True
        elif token == "--dry-run":
            dry_run = True
        elif token in ("--lines", "--since", "--kind", "--harness", "--scope"):
            index, value = _consume(arguments, index)
            if token == "--lines":
                lines = value
            elif token == "--since":
                since = value
            elif token == "--kind":
                kind = value
            elif token == "--harness":
                harness = value
            else:
                scope = value
        elif token.startswith("-"):
            raise console.LogsError(f"unsupported option '{token}' for {action}")
        elif name:
            raise console.LogsError(f"{action} takes exactly one log name")
        else:
            name = token
        index += 1
    if not name:
        raise console.LogsError(f"{action} requires a log name")
    return Options(
        name=name,
        scope=scope,
        as_json=as_json,
        dry_run=dry_run,
        since=since,
        kind=kind,
        harness=harness,
        lines=lines,
    )


def label(arguments: Sequence[str]) -> Options:
    """Return the options of ``label``, which takes one id and one verdict."""
    log_id = ""
    verdict = ""
    note = ""
    log_name = ""
    dry_run = False
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--note":
            index, note = _consume(arguments, index)
        elif token == "--log":
            index, log_name = _consume(arguments, index)
        elif token == "--dry-run":
            dry_run = True
        elif token.startswith("-"):
            raise console.LogsError(f"unsupported option '{token}' for label")
        elif not log_id:
            log_id = token
        elif not verdict:
            verdict = token
        else:
            raise console.LogsError("label takes an id and a verdict")
        index += 1
    if not log_id or not verdict:
        raise console.LogsError("label requires an id and a verdict")
    return Options(
        label_id=log_id,
        label_verdict=verdict,
        note=note,
        label_log=log_name,
        dry_run=dry_run,
    )


def control(action: str, arguments: Sequence[str], *, scope: str) -> Options:
    """Return the options of ``rotate``, ``expire``, ``gc`` or ``stats``."""
    name = ""
    as_json = False
    dry_run = False
    max_size = ""
    max_files = ""
    compress = ""
    expiry = ""
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in ("--scope", "--max-size", "--max-files", "--compress"):
            index, value = _consume(arguments, index)
            if token == "--scope":
                scope = value
            elif token == "--max-size":
                max_size = value
            elif token == "--max-files":
                max_files = value
            else:
                compress = value
        elif token == "--expiry":
            index, expiry = _consume(arguments, index)
        elif token == "--log":
            index, name = _consume(arguments, index)
        elif token == "--json":
            as_json = True
        elif token == "--dry-run":
            dry_run = True
        elif token.startswith("-"):
            raise console.LogsError(f"unsupported option '{token}' for {action}")
        else:
            raise console.LogsError(f"{action} takes no positional argument")
        index += 1
    return Options(
        name=name,
        scope=scope,
        as_json=as_json,
        dry_run=dry_run,
        max_size=max_size,
        max_files=max_files,
        compress=compress,
        expiry=expiry,
    )


def scope_only(arguments: Sequence[str], *, scope: str) -> str:
    """Return the scope ``--list-logs`` names, accepting ``--json`` as a no-op."""
    current = scope
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--scope":
            index, current = _consume(arguments, index)
        elif token == "--json":
            # WHY accepted: the shell took it for forward compatibility and kept
            # printing one name per line, so refusing it would change the parse.
            pass
        else:
            raise console.LogsError(f"unsupported option '{token}' for --list-logs")
        index += 1
    return current


def _consume(arguments: Sequence[str], index: int) -> tuple[int, str]:
    """Return the index of ``arguments[index]``'s value and the value itself."""
    if index + 1 >= len(arguments):
        raise console.LogsError(f"{arguments[index]} requires a value")
    return (index + 1, arguments[index + 1])

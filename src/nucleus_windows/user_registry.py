"""The assembled user registry, projected into typed records or printed as JSON.

The assembly is :mod:`nucleus.core.users`, the same code the POSIX consumers
read, so the hosts cannot drift apart. This module resolves the checkout,
assembles the Windows registry, projects the document into the typed records
the apply reads, and prints the document Windows callers index into.

The three failures reported here keep their exact text, so a caller matching on
that text still matches.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, users
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("UserRecord", "assemble", "main", "user_records")

"""The label every error line carries."""
_COMMAND = "Load-UserRegistry"

"""The host whose keyed fields the registry resolves, since only Windows reads it."""
_HOST = "Windows"

"""The environment variable naming the checkout when ``--repo-root`` is absent."""
_REPO_ROOT_ENV = "NUCLEUS_REPO_ROOT"

"""The assembled document's last key, which names a user instead of holding one."""
_PRIMARY_USER = "primaryUser"


@dataclass(frozen=True, slots=True)
class UserRecord:
    """One managed user's record, as the registry document projects it."""

    name: str
    """The username every step is keyed by."""

    home: Path
    """That user's profile directory."""

    dsc_config_files: tuple[str, ...] = ()
    """The per-user DSC files the user's registry entry appends."""

    dev_repos: Mapping[str, JSON] = field(default_factory=dict)
    """The user's ``devRepos`` declaration, which decides the clone step."""


def main(argv: Sequence[str]) -> int:
    """Print the Windows user registry as JSON and return the exit status.

    ``--repo-root`` names the checkout to assemble; without it the checkout is
    ``NUCLEUS_REPO_ROOT`` or the one this module ships in.
    """
    try:
        document = assemble(_repo_root(argv))
    except users.RegistryError as error:
        _emit(str(error), Level.ERROR)
        return 1
    sys.stdout.write(jsonio.dumps(document))
    return 0


def _repo_root(argv: Sequence[str]) -> Path:
    """Return the checkout ``argv`` names, or the one this module ships in."""
    arguments = list(argv)
    named: Path | None = None
    while arguments:
        token = arguments.pop(0)
        if token != "--repo-root":
            raise users.RegistryError(f"unknown argument: {token}")
        if not arguments:
            raise users.RegistryError("--repo-root requires a value")
        named = Path(arguments.pop(0))
    if named is not None:
        return named
    from_environment = os.environ.get(_REPO_ROOT_ENV, "")
    if from_environment.strip():
        return Path(from_environment)
    return Path(__file__).resolve().parents[2]


def assemble(root: Path) -> Mapping[str, JSON]:
    """Return the registry under ``root`` projected to the Windows registry document.

    A user without a ``homeDirectory`` is refused by name rather than carried as
    null, and an empty registry is refused at all, before any caller sees a
    record it could not place.
    """
    users_root = root / "src" / "users"
    if not users_root.is_dir():
        raise users.RegistryError(f"User registry root not found: {users_root}")
    assembled = users.assemble(root, _HOST)
    named: list[tuple[str, Mapping[str, JSON]]] = []
    for name, record in assembled.items():
        if name == _PRIMARY_USER:
            continue
        # WHY the cast: the assembly projects every user through one fixed
        # object shape, so each entry is an object and the alias's loss of its
        # type arguments is all that stands between it and the test.
        entry = cast("Mapping[str, JSON]", record)
        directory = entry.get("homeDirectory")
        if not isinstance(directory, str) or not directory.strip():
            raise users.RegistryError(f"User '{name}' missing required 'homeDirectory'")
        named.append((name, entry))
    if not named:
        raise users.RegistryError("User registry contains no users")
    primary = assembled.get(_PRIMARY_USER)
    return {
        "users": [{"name": name, **entry} for name, entry in named],
        "primaryUser": next(
            (
                {"name": name, **entry}
                for name, entry in named
                if entry.get("isPrimary") is True and name == primary
            ),
            None,
        ),
    }


def user_records(document: Mapping[str, JSON]) -> tuple[UserRecord, ...]:
    """Return the registry document's users, rejecting a record it cannot place."""
    rows = document.get("users")
    if not isinstance(rows, list):
        raise users.RegistryError("the user registry carries no users list")
    records: list[UserRecord] = []
    for row in cast("list[JSON]", rows):
        if not isinstance(row, Mapping):
            raise users.RegistryError(
                "the user registry carries a record that is not an object"
            )
        body = cast("Mapping[str, JSON]", row)
        name = body.get("name")
        home = body.get("homeDirectory")
        if not isinstance(name, str) or not isinstance(home, str):
            raise users.RegistryError(
                "the user registry carries a record with no home directory"
            )
        declared = body.get("dscConfigFiles")
        dev_repos = body.get("devRepos")
        records.append(
            UserRecord(
                name=name,
                home=Path(home),
                dsc_config_files=tuple(
                    entry for entry in _list(declared) if isinstance(entry, str)
                ),
                dev_repos=(
                    cast("Mapping[str, JSON]", dev_repos)
                    if isinstance(dev_repos, Mapping)
                    else {}
                ),
            )
        )
    return tuple(records)


def _list(value: JSON) -> list[JSON]:
    """Return ``value`` as a list, or an empty list when it is not one."""
    return cast("list[JSON]", value) if isinstance(value, list) else []


def _emit(message: str, level: Level | None) -> None:
    """Write one console line for ``_COMMAND`` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

"""The assembled user registry, as ``Load-UserRegistry.ps1`` hands it to PowerShell.

The assembly is `nucleus.core.users`, the same code the POSIX consumers read, so
the hosts cannot drift apart. This module is the command the Windows module runs
in place of its own merge: it resolves the checkout, assembles the Windows
registry, and prints the ``users``/``primaryUser`` document the PowerShell
callers index into.

The three failures the original reported survive here with the original text,
so a caller matching on that text still matches.
"""

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, users
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("assemble", "main")

"""The label every error line carries, as the PowerShell module spelled it."""
_COMMAND = "Load-UserRegistry"

"""The host whose keyed fields the registry resolves, since only Windows reads it."""
_HOST = "Windows"

"""The environment variable naming the checkout when ``--repo-root`` is absent."""
_REPO_ROOT_ENV = "NUCLEUS_REPO_ROOT"

"""The assembled document's last key, which names a user instead of holding one."""
_PRIMARY_USER = "primaryUser"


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
    """Return the registry under ``root`` projected to the PowerShell document.

    A user without a ``homeDirectory`` is refused by name rather than carried as
    null, and an empty registry is refused at all: each was a refusal the
    original made before any caller saw a record it could not place.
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


def _emit(message: str, level: Level | None) -> None:
    """Write one console line for the command the original reported under."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

"""The LibreOffice profile on Windows: where it lives and who it is converged for.

``Sync-LibreOfficeXcu.ps1`` merged a fixed set of registry entries into each
managed user's profile and removed exactly those on disable. The file format,
the entry policy, and the merge itself are shared with the POSIX hosts in
:mod:`nucleus.core.libreoffice`; only the profile location and the multi-user
walk are this host's.
"""

import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, user_overlay
from nucleus.core.jsonio import JSON
from nucleus.core.libreoffice import LibreOfficeError, entries, merge, remove
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("converge",)

"""The command every reported line carries."""
_LABEL = "libreoffice"

"""The overlay config name the settings are resolved from."""
_CONFIG = "libreoffice"

"""The overlay file below that config."""
_RELATIVE = "libreoffice.json"

"""The profile file, below the user's roaming application data."""
_PROFILE = Path(
    "AppData", "Roaming", "LibreOffice", "4", "user", "registrymodifications.xcu"
)


def converge(
    users: Iterable[Mapping[str, JSON]],
    repo_root: Path,
    *,
    enabled: bool,
) -> None:
    """Merge or remove each user's managed LibreOffice entries.

    Raises:
        LibreOfficeError: When a user record carries neither a name nor a home
            directory, because the profile cannot be located without them.
    """
    for record in users:
        user = _required(record, "name")
        home = Path(_required(record, "homeDirectory"))
        declared = entries(_settings(user, repo_root))
        if not declared:
            _report(
                Level.NOTICE, f"No managed LibreOffice entries for {user}, skipping."
            )
            continue
        profile = home / _PROFILE
        if enabled:
            merge(profile, declared)
            _report(Level.NOTICE, f"LibreOffice XCU entries synced for {user}.")
            continue
        if not profile.is_file():
            _report(Level.NOTICE, f"LibreOffice XCU cleanup complete for {user}.")
            continue
        remove(profile, declared)
        _report(Level.NOTICE, f"LibreOffice XCU cleanup complete for {user}.")


def _settings(user: str, repo_root: Path) -> Mapping[str, JSON]:
    """Return the overlay settings for ``user``.

    Raises:
        LibreOfficeError: When the overlay is not an object.
    """
    path = user_overlay.resolve_user_config_file(user, _CONFIG, _RELATIVE, repo_root)
    document = jsonio.read(path)
    if not isinstance(document, Mapping):
        raise LibreOfficeError(f"LibreOffice settings are not an object: {path}")
    return cast("Mapping[str, JSON]", document)


def _required(record: Mapping[str, JSON], key: str) -> str:
    """Return ``record[key]`` as a non-empty string.

    Raises:
        LibreOfficeError: When the key is absent, not a string, or blank.
    """
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LibreOfficeError(f"a user record carries no {key}")
    return value


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

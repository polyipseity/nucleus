"""Pre-trusting shared directories in pi coding agent's project trust database.

Pi records project trust decisions in ``~/.pi/agent/trust.json`` (Windows:
``%USERPROFILE%\\.pi\\agent\\trust.json``). The shared path list lives in
``src/scripts/editors/trust-paths.json`` and is the same list the POSIX
``trust-pi-project.py`` and VSCode workspace trust read, so all three editors
trust the same directories.

A no-op when disabled, when the path list is absent or holds no directory, or
when every entry is already trusted. IO errors are reported and the apply run
continues.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("set_pi_project_trust",)

"""The command label every line of this module carries."""
_COMMAND = "pi-project-trust"

"""The shared trust path list, relative to the repository root."""
_TRUST_PATHS = Path("src") / "scripts" / "editors" / "trust-paths.json"

"""The directory below the user home that holds pi's per-agent state."""
_AGENT_DIR = Path(".pi") / "agent"

"""The trust database file name inside :data:`_AGENT_DIR`."""
_TRUST_FILE = "trust.json"


def set_pi_project_trust(*, repo_root: Path, enabled: bool = True) -> None:
    """Write a trusted entry for every shared directory in pi's trust database.

    ``repo_root`` locates ``src/scripts/editors/trust-paths.json``. Each listed
    path has a leading ``~`` expanded to the user home and is then made absolute,
    which is the key pi itself stores. A path that is not an existing directory
    is reported and skipped.

    Nothing is written when ``enabled`` is false, when the list is missing or
    empty, or when every entry is already trusted.
    """
    if not enabled:
        _emit("Set-PiProjectTrust: disabled; skipping", None)
        return
    trust_paths_file = repo_root / _TRUST_PATHS
    if not trust_paths_file.exists():
        _emit(
            f"Set-PiProjectTrust: trust-paths.json not found at {trust_paths_file}; "
            "skipping",
            Level.WARNING,
        )
        return
    raw_paths = _path_list(trust_paths_file)
    if not raw_paths:
        return
    trust_path = _home() / _AGENT_DIR / _TRUST_FILE
    trust_data = _existing_trust(trust_path)
    added = False
    for raw in raw_paths:
        canonical = _canonical(raw)
        if not canonical.is_dir():
            _emit(f"Set-PiProjectTrust: skipping {canonical} (not a directory)", None)
            continue
        if trust_data.get(str(canonical)) is not True:
            trust_data[str(canonical)] = True
            added = True
    if not added:
        return
    try:
        jsonio.write_atomic(trust_path, _bool_members(trust_data))
    except OSError as error:
        _emit(f"Set-PiProjectTrust: {trust_path} - {error}", Level.WARNING)
        return
    _emit(
        f"Set-PiProjectTrust: trusted {len(trust_data)} path(s) in {trust_path}",
        None,
    )


def _home() -> Path:
    """Return the invoking user's profile directory.

    WHY: it is what the original read, and ``Path.home()`` ignores it on
    Windows, where ``ntpath`` resolves ``~`` from ``USERPROFILE``; a process that
    leaves ``HOME`` unset reaches the same profile there.
    """
    home = os.environ.get("HOME")
    return Path(home) if bool(home) else Path.home()


def _path_list(trust_paths_file: Path) -> tuple[str, ...]:
    """Return the ``paths`` entries of ``trust_paths_file`` as strings."""
    config = jsonio.read(trust_paths_file)
    if not isinstance(config, Mapping):
        return ()
    mapping = cast("Mapping[str, JSON]", config)
    paths = mapping.get("paths")
    if not isinstance(paths, (list, tuple)):
        return ()
    return tuple(item for item in paths if isinstance(item, str))


def _existing_trust(trust_path: Path) -> dict[str, bool]:
    """Return the trusted entries of ``trust_path``, empty when it cannot be read.

    Only boolean members carry over: a pi trust database is a path-to-boolean
    object, and anything else in the file is not a trust decision.
    """
    if not trust_path.exists():
        return {}
    try:
        existing = jsonio.read(trust_path)
    except (OSError, ValueError) as error:
        _emit(
            f"Set-PiProjectTrust: could not read {trust_path} - {error}",
            Level.WARNING,
        )
        return {}
    return _bool_members(existing)


def _bool_members(value: JSON) -> dict[str, bool]:
    """Return the boolean members of ``value``, or none when it is not an object."""
    if not isinstance(value, Mapping):
        return {}
    mapping = cast("Mapping[str, JSON]", value)
    return {key: item for key, item in mapping.items() if isinstance(item, bool)}


def _canonical(raw: str) -> Path:
    """Return ``raw`` with ``~`` expanded and normalized to an absolute path.

    WHY: the original called ``Path.GetFullPath``, which normalizes without
    resolving symlinks, so the stored key keeps the spelling pi was handed rather
    than the link target ``realpath`` would produce.
    """
    expanded = raw.replace("~", str(_home()), 1) if raw.startswith("~") else raw
    try:
        return Path(os.path.abspath(expanded))
    except OSError:
        return Path(expanded)


def _emit(message: str, level: Level | None) -> None:
    """Write one console line for :data:`_COMMAND` at ``level``."""
    output.emit(
        _COMMAND,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

"""Pre-trusting shared directories in pi coding agent's project trust database.

Pi records project trust decisions in ``~/.pi/agent/trust.json`` (Windows:
``%USERPROFILE%\\.pi\\agent\\trust.json``). The shared path list lives in
``src/nucleus_utils/configs/trust-paths.json`` and is the same list the POSIX
:mod:`nucleus_utils.trust_pi` and VSCode workspace trust read, so all three
editors trust the same directories.

A no-op when disabled, when the path list is absent or holds no directory, or
when every entry is already trusted. IO errors are reported and the apply run
continues.
"""

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level
from nucleus_utils import trust_pi

"""Public API of this module."""
__all__ = ("set_pi_project_trust",)

"""The command label every line of this module carries."""
_COMMAND = "pi-project-trust"

"""The directory below the user home that holds pi's per-agent state."""
_AGENT_DIR = Path(".pi") / "agent"

"""The trust database file name inside :data:`_AGENT_DIR`."""
_TRUST_FILE = "trust.json"


def set_pi_project_trust(*, repo_root: Path, enabled: bool = True) -> None:
    """Write a trusted entry for every shared directory in pi's trust database.

    ``repo_root`` locates ``src/nucleus_utils/configs/trust-paths.json``. Each listed
    path has a leading ``~`` expanded to the user home and is then made absolute,
    which is the key pi itself stores. A path that is not an existing directory
    is reported and skipped.

    Nothing is written when ``enabled`` is false, when the list is missing or
    empty, or when every entry is already trusted.
    """
    if not enabled:
        _emit("Set-PiProjectTrust: disabled; skipping", None)
        return
    trust_paths_file = repo_root / trust_pi.TRUST_PATHS
    if not trust_paths_file.exists():
        _emit(
            f"Set-PiProjectTrust: trust-paths.json not found at {trust_paths_file}; "
            "skipping",
            Level.WARNING,
        )
        return
    raw_paths = _load_paths(trust_paths_file)
    if raw_paths is None:
        return
    if not raw_paths:
        return
    trust_path = trust_pi.home_dir() / _AGENT_DIR / _TRUST_FILE
    trust_data = _existing_trust(trust_path)
    added = False
    for raw in raw_paths:
        canonical = trust_pi.canonical_path(raw, resolve_symlinks=False)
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


def _load_paths(trust_paths_file: Path) -> tuple[str, ...] | None:
    """Return the shared trust paths, reporting a read failure and skipping.

    Returns:
        The path list, or ``None`` when the file cannot be read or parsed.
    """
    try:
        return trust_pi.load_trust_paths(trust_paths_file)
    except (OSError, ValueError) as error:
        _emit(
            f"Set-PiProjectTrust: could not read {trust_paths_file} - {error}",
            Level.WARNING,
        )
        return None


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

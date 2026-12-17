"""Pre-trusting shared directories in VS Code's workspace trust database.

VS Code records workspace trust under ``content.trust.model.key`` in each
channel's ``state.vscdb``, which lives in ``globalStorage`` below the channel's
``User`` directory — not in ``settings.json``. The shared path list lives in
``src/scripts/editors/trust-paths.json`` and is the same list the POSIX
``trust-vscode-workspace.py`` and pi's project trust read, so all three editors
trust the same directories.

The original shelled out to bun with a ``.mjs`` helper for the SQLite work; this
module opens the databases itself and keeps the reported lines and the merge.

A no-op when disabled, when the path list is absent or names no existing path,
when a channel's database is absent (never installed or never launched), or when
every entry is already trusted. A database that cannot be read or written is
reported and the apply run continues, because VS Code being open is not a
convergence failure.
"""

import os
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("set_vscode_workspace_trust",)

"""The command label every line of this module carries."""
_COMMAND = "vscode-workspace-trust"

"""The shared trust path list, relative to the repository root."""
_TRUST_PATHS = Path("src") / "scripts" / "editors" / "trust-paths.json"

"""The VS Code channels whose trust databases are written."""
_CHANNELS = ("Code", "Code - Insiders")

"""The per-user state file inside a channel's directory that holds workspace trust."""
_STATE_FILE = Path("User") / "globalStorage" / "state.vscdb"

"""The SQLite key holding the workspace trust model."""
_TRUST_KEY = "content.trust.model.key"


def set_vscode_workspace_trust(*, repo_root: Path, enabled: bool = True) -> None:
    """Trust every shared directory in each VS Code channel's trust database.

    ``repo_root`` locates ``src/scripts/editors/trust-paths.json``. Each listed
    path has a leading ``~/`` expanded to the user profile directory and is then
    stored as the path of a ``file`` URI, which is the key VS Code itself writes.
    A path that does not exist is reported and skipped.
    """
    if not enabled:
        _emit("Set-VSCodeWorkspaceTrust: disabled; skipping", None)
        return
    trust_paths_file = repo_root / _TRUST_PATHS
    if not trust_paths_file.exists():
        _emit(
            f"Set-VSCodeWorkspaceTrust: trust-paths.json not found at "
            f"{trust_paths_file}; skipping",
            Level.WARNING,
        )
        return
    try:
        raw_paths = _path_list(trust_paths_file)
    except (OSError, ValueError) as error:
        _emit(
            f"could not read {trust_paths_file} - {error}",
            Level.WARNING,
        )
        return
    uri_paths: list[str] = []
    for raw in raw_paths:
        expanded = _expand(raw)
        if not expanded.exists():
            _emit(f"skipping {expanded} (not a directory)", None)
            continue
        uri_paths.append(_uri_path(expanded))
    if not uri_paths:
        return
    for database in _state_databases():
        if not database.exists():
            continue
        try:
            written = _write_trust(database, uri_paths)
        except (OSError, sqlite3.Error, ValueError) as error:
            _emit(f"{database} - {error}", Level.WARNING)
            continue
        if written:
            _emit(f"trusted {len(uri_paths)} path(s) in {database}", None)


def _state_databases() -> tuple[Path, ...]:
    """Return the workspace trust database of every VS Code channel.

    An unset application-data directory means this host has no VS Code state
    below it, so the answer is empty rather than a path invented from nowhere.
    """
    app_data = os.environ.get("APPDATA")
    if not bool(app_data):
        return ()
    return tuple(Path(app_data) / channel / _STATE_FILE for channel in _CHANNELS)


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


def _home() -> Path:
    """Return the invoking user's profile directory.

    WHY: it is what the original read, and ``Path.home()`` ignores it on
    Windows, where ``ntpath`` resolves ``~`` from ``USERPROFILE``; a process that
    leaves ``HOME`` unset reaches the same profile there.
    """
    home = os.environ.get("HOME")
    return Path(home) if bool(home) else Path.home()


def _expand(raw: str) -> Path:
    """Return ``raw`` with a leading ``~/`` replaced by the profile directory."""
    if raw.startswith("~/"):
        return _home() / raw[2:]
    return Path(raw)


def _uri_path(path: Path) -> str:
    """Return ``path`` spelled as VS Code spells the path of a ``file`` URI.

    WHY: VS Code lowercases the drive letter and separates with forward slashes,
    so ``C:\\Users\\me\\dev`` is stored as ``/c:/Users/me/dev``; a path with no
    drive letter, which only a non-Windows run produces, keeps its own spelling.
    """
    text = path.as_posix()
    if len(text) > 1 and text[1] == ":":
        return "/" + text[0].lower() + text[1:]
    return text


def _write_trust(database: Path, uri_paths: Sequence[str]) -> bool:
    """Merge ``uri_paths`` into ``database`` and return whether it was written.

    Nothing is written off Windows: VS Code's state file is Windows state, and a
    run elsewhere has none to converge.
    """
    # WHY: VS Code's ``state.vscdb`` below ``%APPDATA%`` is the one side effect
    # this module has, and it is a Windows-only location, so the write stays
    # unexercised on any other host rather than inventing state there.
    if sys.platform != "win32":
        return False
    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_TRUST_KEY,)
        ).fetchone()
        stored = row[0] if row is not None else None
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8", errors="replace")
        model = (
            jsonio.loads(stored, source=str(database))
            if isinstance(stored, str)
            else {}
        )
        data, entries = _split(model)
        added = False
        for uri_path in uri_paths:
            if any(_is_trusted(entry, uri_path) for entry in entries):
                continue
            entries.append(
                {
                    "uri": {"$mid": 1, "path": uri_path, "scheme": "file"},
                    "trusted": True,
                }
            )
            added = True
        if not added:
            return False
        data["uriTrustInfo"] = entries
        connection.execute(
            "INSERT OR REPLACE INTO ItemTable (key, value) VALUES (?, ?)",
            (_TRUST_KEY, jsonio.dumps(data)),
        )
        connection.commit()
        return True
    finally:
        connection.close()


def _split(model: JSON) -> tuple[dict[str, JSON], list[JSON]]:
    """Return the members of the trust model ``model`` and its trust entries.

    Every member other than ``uriTrustInfo`` is kept, because the model is
    written back whole and VS Code holds its own state in the same object.
    """
    if not isinstance(model, Mapping):
        return {}, []
    data = dict(cast("Mapping[str, JSON]", model))
    entries = data.get("uriTrustInfo")
    return data, list(entries) if isinstance(entries, list) else []


def _is_trusted(entry: JSON, uri_path: str) -> bool:
    """Return whether ``entry`` already trusts ``uri_path`` as a ``file`` URI."""
    if not isinstance(entry, Mapping):
        return False
    uri = cast("Mapping[str, JSON]", entry).get("uri")
    if not isinstance(uri, Mapping):
        return False
    target = cast("Mapping[str, JSON]", uri)
    return target.get("path") == uri_path and target.get("scheme") == "file"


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

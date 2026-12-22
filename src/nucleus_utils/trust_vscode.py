"""Trust directories in VS Code's workspace trust database (state.vscdb).

Reads the shared trust path list from ``configs/trust-paths.json`` and inserts
trust entries for each path into VS Code's per-channel globalStorage SQLite
database. Handles both stable and insiders channels. Non-fatal on
locked/absent databases.
"""

import json
import os
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON
from nucleus_utils.trust_pi import (
    TRUST_PATHS,
    TRUST_PATHS_FILE,
    expand_home,
    home_dir,
    load_trust_paths,
)

"""Public API of this module."""
__all__ = (
    "CHANNELS",
    "STATE_FILE",
    "TRUST_KEY",
    "TRUST_PATHS",
    "TRUST_PATHS_FILE",
    "expand_home",
    "home_dir",
    "load_trust_paths",
    "main",
    "uri_path",
)

"""The VS Code channels whose trust databases are read."""
CHANNELS = ("Code", "Code - Insiders")

"""The per-user state file inside a channel's directory that holds workspace trust."""
STATE_FILE = Path("User") / "globalStorage" / "state.vscdb"

"""The SQLite key holding the workspace trust model."""
TRUST_KEY = "content.trust.model.key"


def uri_path(path: Path) -> str:
    """Return ``path`` spelled as VS Code spells the path of a ``file`` URI.

    WHY: VS Code lowercases the drive letter and separates with forward slashes,
    so ``C:\\Users\\me\\dev`` is stored as ``/c:/Users/me/dev``; a path with no
    drive letter, which only a non-Windows run produces, keeps its own spelling.
    """
    text = path.as_posix()
    if len(text) > 1 and text[1] == ":":
        return "/" + text[0].lower() + text[1:]
    return text


def _state_databases(home: str) -> tuple[str, ...]:
    """Return the POSIX state database paths for both channels."""
    if sys.platform == "darwin":
        app_support = os.path.join(home, "Library", "Application Support")
        return (
            os.path.join(app_support, "Code", "User", "globalStorage", "state.vscdb"),
            os.path.join(
                app_support, "Code - Insiders", "User", "globalStorage", "state.vscdb"
            ),
        )
    config_home = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
    return (
        os.path.join(config_home, "Code", "User", "globalStorage", "state.vscdb"),
        os.path.join(
            config_home, "Code - Insiders", "User", "globalStorage", "state.vscdb"
        ),
    )


def _trusted_paths(home: str) -> tuple[str, ...]:
    """Return the existing directories the shared trust list names."""
    focused: list[str] = []
    for raw in load_trust_paths(TRUST_PATHS_FILE):
        expanded = expand_home(raw)
        if expanded.is_dir():
            focused.append(str(expanded))
        else:
            print(
                "vscode-trust: skipping", expanded, "(not a directory)", file=sys.stderr
            )
    return tuple(focused)


def _write_paths(db_path: str, trusted: Sequence[str]) -> None:
    """Insert every untrusted directory into one channel's state database."""
    connection = sqlite3.connect(db_path, timeout=5)
    try:
        cur = connection.cursor()
        cur.execute("SELECT value FROM ItemTable WHERE key = ?", (TRUST_KEY,))
        row = cur.fetchone()
        if row:
            loaded = jsonio.loads(str(row[0]))
            data = (
                cast("Mapping[str, JSON]", loaded)
                if isinstance(loaded, Mapping)
                else {}
            )
            entries = list(cast("list[JSON]", data.get("uriTrustInfo", [])))
        else:
            data = {}
            entries = []
        added = False
        for path in trusted:
            already_trusted = any(
                isinstance(entry, Mapping)
                and isinstance(entry.get("uri"), Mapping)
                and cast("Mapping[str, JSON]", entry["uri"]).get("path") == path
                and cast("Mapping[str, JSON]", entry["uri"]).get("scheme") == "file"
                for entry in entries
            )
            if not already_trusted:
                entries.append(
                    {
                        "uri": {"$mid": 1, "path": path, "scheme": "file"},
                        "trusted": True,
                    }
                )
                added = True
        if not added:
            return
        payload = dict(data)
        payload["uriTrustInfo"] = entries
        cur.execute(
            "INSERT OR REPLACE INTO ItemTable (key, value) VALUES (?, ?)",
            (TRUST_KEY, json.dumps(payload, separators=(",", ":"))),
        )
        connection.commit()
        print(
            "vscode-trust: trusted",
            len(trusted),
            "path(s) in",
            db_path,
            file=sys.stderr,
        )
    finally:
        connection.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Trust each listed directory in VS Code's state databases and return success."""
    del argv
    if not TRUST_PATHS_FILE.is_file():
        print("vscode-trust: warning:", TRUST_PATHS_FILE, "not found", file=sys.stderr)
        return 0
    try:
        trusted = _trusted_paths(os.environ.get("HOME", ""))
    except (OSError, ValueError) as error:
        print("vscode-trust: warning:", TRUST_PATHS_FILE, "-", error, file=sys.stderr)
        return 0
    if not trusted:
        return 0
    for db_path in _state_databases(os.environ.get("HOME", "")):
        if not os.path.isfile(db_path):
            continue
        try:
            _write_paths(db_path, trusted)
        except (sqlite3.Error, OSError, ValueError) as error:
            print("vscode-trust: warning:", db_path, "-", error, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

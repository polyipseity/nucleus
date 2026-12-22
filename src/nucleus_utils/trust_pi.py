"""Trust directories in pi coding agent's project trust database (trust.json).

Reads the shared trust path list from ``configs/trust-paths.json`` and inserts
trust entries for each canonicalized path into ``~/.pi/agent/trust.json``.
The shared path-list helpers are also used by :mod:`nucleus_utils.trust_vscode`
and the Windows editor trust modules. Non-fatal on IO errors.
"""

import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "TRUST_PATHS",
    "TRUST_PATHS_FILE",
    "canonical_path",
    "expand_home",
    "home_dir",
    "load_trust_paths",
    "main",
)

"""The shared trust path list, relative to the repository root."""
TRUST_PATHS = Path("src") / "nucleus_utils" / "configs" / "trust-paths.json"

"""The shared trust path list beside this package."""
TRUST_PATHS_FILE = Path(__file__).resolve().parent / "configs" / "trust-paths.json"


def home_dir() -> Path:
    """Return the invoking user's profile directory.

    WHY: read ``HOME`` first; ``Path.home()`` ignores it on Windows, where
    ``ntpath`` resolves ``~`` from ``USERPROFILE``; a process that leaves
    ``HOME`` unset reaches the same profile there.
    """
    home = os.environ.get("HOME")
    return Path(home) if bool(home) else Path.home()


def expand_home(raw: str) -> Path:
    """Return ``raw`` with a leading ``~`` replaced by the profile directory."""
    if raw.startswith("~"):
        return Path(f"{home_dir()}{raw[1:]}")
    return Path(raw)


def canonical_path(raw: str, *, resolve_symlinks: bool) -> Path:
    """Return ``raw`` with ``~`` expanded and normalized to an absolute path.

    ``resolve_symlinks`` follows a path through links, which is what pi's own
    canonicalizer does. The Windows trust module keeps the spelling it was
    handed, so it normalizes without resolving symlinks.
    """
    expanded = expand_home(raw)
    try:
        return Path(
            os.path.realpath(expanded)
            if resolve_symlinks
            else os.path.abspath(expanded)
        )
    except OSError:
        return expanded


def load_trust_paths(path: Path) -> tuple[str, ...]:
    """Return the ``paths`` entries of ``path`` as strings."""
    config = jsonio.read(path)
    if not isinstance(config, Mapping):
        return ()
    mapping = cast("Mapping[str, JSON]", config)
    paths = mapping.get("paths")
    if not isinstance(paths, (list, tuple)):
        return ()
    return tuple(item for item in paths if isinstance(item, str))


def main(argv: Sequence[str] | None = None) -> int:
    """Trust each listed directory in pi's trust database and return success."""
    del argv
    home = os.environ.get("HOME", "")
    if not home:
        print("pi-trust: warning: HOME not set", file=sys.stderr)
        return 0
    if not TRUST_PATHS_FILE.is_file():
        print("pi-trust: warning:", TRUST_PATHS_FILE, "not found", file=sys.stderr)
        return 0
    try:
        raw_paths = load_trust_paths(TRUST_PATHS_FILE)
    except (OSError, ValueError) as error:
        print("pi-trust: warning:", TRUST_PATHS_FILE, "-", error, file=sys.stderr)
        return 0

    paths_to_trust: list[str] = []
    for raw in raw_paths:
        canonical = canonical_path(raw, resolve_symlinks=True)
        if canonical.is_dir():
            paths_to_trust.append(str(canonical))
        else:
            print("pi-trust: skipping", canonical, "(not a directory)", file=sys.stderr)

    if not paths_to_trust:
        return 0

    trust_dir = os.path.join(home, ".pi", "agent")
    trust_path = os.path.join(trust_dir, "trust.json")
    trust_data: dict[str, bool] = {}
    if os.path.isfile(trust_path):
        try:
            with open(trust_path, encoding="utf-8") as handle:
                loaded: object = json.load(handle)
            if isinstance(loaded, Mapping):
                trust_data = {
                    key: value
                    for key, value in cast("Mapping[str, object]", loaded).items()
                    if isinstance(value, bool)
                }
        except (json.JSONDecodeError, OSError) as error:
            print(
                "pi-trust: warning: could not read",
                trust_path,
                "-",
                error,
                file=sys.stderr,
            )
            trust_data = {}

    added = False
    for path in paths_to_trust:
        if trust_data.get(path) is not True:
            trust_data[path] = True
            added = True

    if not added:
        return 0

    try:
        os.makedirs(trust_dir, exist_ok=True)
        sorted_data = dict(sorted(trust_data.items()))
        with open(trust_path, "w", encoding="utf-8") as handle:
            json.dump(sorted_data, handle, indent=2)
            handle.write("\n")
        print(
            "pi-trust: trusted",
            len(paths_to_trust),
            "path(s) in",
            trust_path,
            file=sys.stderr,
        )
    except OSError as error:
        print("pi-trust: warning:", trust_path, "-", error, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""``user-config``: resolving a per-user overlay source during activation.

The activation steps link editor and agent config out of ``src/users/<user>/``
with ``src/users/default/`` as the fallback. :mod:`nucleus.core.user_overlay`
owns that lookup, and these verbs expose it to the shell steps that still carry a
``nucleus utils`` path.

Every verb takes the checkout root the caller resolved with ``derive_repo_root``.
A Nix store snapshot is refused: it is read-only, so a link into it would deploy
a config that never changes. That is the same refusal the shell resolver made
before ``derive_repo_root`` did it for the caller.
"""

import sys
from pathlib import Path

from nucleus.core import user_overlay
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The root prefix a resolver must never deploy from."""
_STORE_PREFIX = "/nix/store/"


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``user-config`` verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.USER_CONFIG)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "entry":
        return _entry(rest)
    if verb == "file":
        return _file(rest)
    if verb == "list":
        return _list(rest)
    error(f"unknown verb: {verb}")
    sys.stderr.write(usage.USER_CONFIG)
    return 1


def _entry(args: tuple[str, ...]) -> int:
    """Print the first-level entry path for one config of one user."""
    if len(args) != 4:
        sys.stderr.write(usage.USER_CONFIG)
        return 1
    root = _root(args[0])
    if root is None:
        return 1
    user, config_name, entry_name = args[1:]
    try:
        path = user_overlay.resolve_user_config_first_level_entry(
            user, config_name, entry_name, root
        )
    except user_overlay.ConfigResolveError as cause:
        error(str(cause))
        return 1
    _print_path(path)
    return 0


def _file(args: tuple[str, ...]) -> int:
    """Print the file path a first-level overlay merge selects."""
    if len(args) != 4:
        sys.stderr.write(usage.USER_CONFIG)
        return 1
    root = _root(args[0])
    if root is None:
        return 1
    user, config_name, relative_path = args[1:]
    try:
        path = user_overlay.resolve_user_config_file(
            user, config_name, relative_path, root
        )
    except user_overlay.ConfigResolveError as cause:
        error(str(cause))
        return 1
    _print_path(path)
    return 0


def _list(args: tuple[str, ...]) -> int:
    """Print every first-level entry name, per-user and default merged."""
    if len(args) != 3:
        sys.stderr.write(usage.USER_CONFIG)
        return 1
    root = _root(args[0])
    if root is None:
        return 1
    user, config_name = args[1:]
    for entry_name in user_overlay.user_config_first_level_entry_list(
        user, config_name, root
    ):
        sys.stdout.write(f"{entry_name}\n")
    return 0


def _root(value: str) -> Path | None:
    """Return ``value`` as a deployable checkout root, or error and return none."""
    root = Path(value)
    if str(root).startswith(_STORE_PREFIX):
        error(f"refusing Nix store repo-root: {root}")
        return None
    return root


def _print_path(path: Path) -> None:
    """Write one resolved path, without the shell's trailing-newline trimming."""
    sys.stdout.write(f"{path}\n")

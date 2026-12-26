"""``user-config``: resolving a per-user overlay source during activation.

The activation steps link editor and agent config out of ``src/users/<user>/``
with ``src/users/default/`` as the fallback. :mod:`nucleus.core.user_overlay`
owns that lookup, and these verbs expose it on the ``nucleus utils`` command
line.

Every verb takes the checkout root the caller resolved with ``derive_repo_root``.
A Nix store snapshot is refused: it is read-only, so a link into it would deploy
a config that never changes.
"""

import sys
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import user_overlay
from nucleus.core.cli import Parsed
from nucleus_utils.console import error
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)

"""The root prefix a resolver must never deploy from."""
_STORE_PREFIX = "/nix/store/"


def run(parsed: Parsed) -> int:
    """Resolve one user-config verb from the parsed invocation."""
    verb = require_action(parsed, ("entry", "file", "list"))
    root = _root(core_cli.value(parsed, "repo-root"))
    if root is None:
        return 1
    user = core_cli.value(parsed, "user")
    config_name = core_cli.value(parsed, "config")
    if verb == "entry":
        entry_name = core_cli.value(parsed, "entry")
        try:
            path = user_overlay.resolve_user_config_first_level_entry(
                user, config_name, entry_name, root
            )
        except user_overlay.ConfigResolveError as cause:
            error(str(cause))
            return 1
        _print_path(path)
        return 0
    if verb == "file":
        relative_path = core_cli.value(parsed, "relative")
        try:
            path = user_overlay.resolve_user_config_file(
                user, config_name, relative_path, root
            )
        except user_overlay.ConfigResolveError as cause:
            error(str(cause))
            return 1
        _print_path(path)
        return 0
    if verb == "list":
        for entry_name in user_overlay.user_config_first_level_entry_list(
            user, config_name, root
        ):
            sys.stdout.write(f"{entry_name}\n")
        return 0
    raise RuntimeError(f"unexpected user-config command {verb}")


def _root(value: str) -> Path | None:
    """Return ``value`` as a deployable checkout root, or error and return none."""
    root = Path(value)
    if str(root).startswith(_STORE_PREFIX):
        error(f"refusing Nix store repo-root: {root}")
        return None
    return root


def _print_path(path: Path) -> None:
    """Write one resolved path with a trailing newline."""
    sys.stdout.write(f"{path}\n")

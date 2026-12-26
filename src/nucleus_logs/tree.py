"""The log tree an activation creates before any service starts.

Provisioning creates the SYSTEM and USER log subdirectories so every capture
target exists on disk before the service that writes it runs, and chowns the
user tree to the service owner. The paths and the ownership rules are here; the
directory list itself is declared by the host activation, which reads it from
``src/nucleus_svc/services.json``.

WHY the console user supplies the home and owner on macOS: activation can run
before anyone logs in, where ``$HOME`` is root's, and a tree under root's home is
one no service reads. A headless or SSH run therefore provisions nothing and
leaves it to the next apply that has a console user, rather than guessing.

WHY the SYSTEM ownership fix tolerates a missing subdirectory: a system log
directory is created by a service's own first write, so on a first apply some do
not exist yet, and failing the step there would block the whole activation.
"""

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs, stream
from nucleus_logs import console

"""The label every log command line carries."""
_LABEL = "logs"

"""Public API of this module."""
__all__ = ("Owner", "Resolution", "Tree", "provision")

"""The macOS device whose owner is the logged-in console session's user."""
_CONSOLE_DEVICE = "/dev/console"

"""The group every macOS user's log tree belongs to."""
_CONSOLE_GROUP = "staff"

"""The directory a user log root defaults to, below the home directory."""
_DEFAULT_USER_ROOT = "nucleus/logs"

"""The user name that means no session is attached, as ``stat`` reports root."""
_ROOT_USER = "root"


@dataclass(frozen=True, slots=True)
class Owner:
    """The ``user:group`` a log tree is chowned to."""

    user: str
    """The owner's user name."""

    group: str
    """The owner's group name."""


@dataclass(frozen=True, slots=True)
class Resolution:
    """The user log root and owner this host's activation resolved."""

    root: Path
    """The user log root, with a leading ``~`` and a relative value expanded."""

    owner: Owner
    """The owner the user tree, and the named system subdirectories, are changed to."""


@dataclass(frozen=True, slots=True)
class Tree:
    """The two log trees and the ownership one activation converges."""

    system_root: Path | None
    """The SYSTEM log root, or ``None`` when this host provisions no system tree."""

    system_subdirs: tuple[str, ...]
    """The subdirectories below the SYSTEM root."""

    user_subdirs: tuple[str, ...]
    """The subdirectories below the USER root."""

    chown_subdirs: tuple[str, ...]
    """The SYSTEM subdirectories to chown to the user, where they exist."""

    user_root: str
    """The user log root as declared, possibly ``~``-relative or empty."""

    user_home: str
    """The user's home directory, empty when the host names no console user."""

    owner: str
    """The declared ``user:group`` owner, empty when the host passes none."""


def provision(tree: Tree) -> None:
    """Create the declared log subdirectories and chown the user tree.

    Raises:
        console.LogsError: When user log directories are requested off macOS and
            the caller supplied neither the user's home nor the owner, since
            neither can be derived there.
    """
    if tree.system_root is not None:
        for subdir in tree.system_subdirs:
            fs.ensure_dir(tree.system_root / subdir)
    if not tree.user_subdirs:
        return
    resolution = _resolve(tree)
    if resolution is None:
        return
    for subdir in tree.user_subdirs:
        fs.ensure_dir(resolution.root / subdir)
    _chown_tree(resolution.root, resolution.owner)
    if tree.system_root is None:
        return
    for subdir in tree.chown_subdirs:
        _chown_where_present(tree.system_root / subdir, resolution.owner)


def _resolve(tree: Tree) -> Resolution | None:
    """Return the user root and owner for this host, or ``None`` to leave it alone.

    Raises:
        console.LogsError: When the host is not macOS and the caller supplied no
            home or owner.
    """
    if sys.platform == "darwin":
        console_user = _console_user()
        if console_user is None:
            # Headless or SSH: leave it to the next apply that has a console user.
            return None
        home = f"/Users/{console_user}"
        return Resolution(
            root=_user_root(tree.user_root, home),
            owner=Owner(console_user, _CONSOLE_GROUP),
        )
    if not tree.user_home or not tree.owner:
        raise console.LogsError("user log dirs requested but no user home/owner given")
    return Resolution(
        root=_user_root(tree.user_root, tree.user_home),
        owner=_parse_owner(tree.owner),
    )


def _user_root(declared: str, home: str) -> Path:
    """Return the user log root, expanded against ``home``.

    An empty value takes ``<home>/nucleus/logs``, ``~/x`` and a relative ``x`` both
    become ``<home>/x``, and an absolute value is kept.
    """
    if not declared:
        return Path(home) / _DEFAULT_USER_ROOT
    if declared.startswith("~/"):
        return Path(home) / declared.removeprefix("~/")
    if not declared.startswith("/"):
        return Path(home) / declared
    return Path(declared)


def _console_user() -> str | None:
    """Return the console session's user name, or ``None`` when none is attached.

    WHY ``stat`` on ``/dev/console``: only the session's own user may own a log
    tree the session's services write, and the device's owner is that user.

    WHY a failed probe is not an error: ``/dev/console`` does not exist in a
    headless or SSH session, which is the case this step defers rather than fixes.
    """
    try:
        completed = stream.run(
            ("/usr/bin/stat", "-f%Su", _CONSOLE_DEVICE),
            display=stream.Display.LIVE,
            label=_LABEL,
            check=False,
            out=sys.stderr,
            err=sys.stderr,
        )
    except OSError:
        return None
    if not completed.ok:
        return None
    user = completed.stdout.strip()
    if not user or user == _ROOT_USER:
        return None
    return user


def _parse_owner(value: str) -> Owner:
    """Return ``value`` split into its user and group.

    Raises:
        console.LogsError: When ``value`` is not ``user:group``, because a chown
            to a guess would move a tree nobody owns.
    """
    user, separator, group = value.partition(":")
    if not separator or not user or not group:
        raise console.LogsError(f"log owner must be user:group, got '{value}'")
    return Owner(user, group)


def _chown_tree(root: Path, owner: Owner) -> None:
    """Chown ``root`` and everything below it, following links only at the root.

    ``chown -R`` dereferences its own operand and leaves the links it meets on the
    way, which is what an activation over the root-to-conventional links needs.

    Raises:
        console.LogsError: When the ownership cannot be changed, because a log
            tree the service cannot write is a failure to report.
    """
    _chown(root, owner, follow=True)
    for directory, subdirectories, filenames in os.walk(root):
        for name in (*subdirectories, *filenames):
            _chown(Path(directory) / name, owner, follow=False)


def _chown_where_present(path: Path, owner: Owner) -> None:
    """Chown ``path`` when it exists, and report nothing when it does not."""
    if not path.exists() and not path.is_symlink():
        return
    _chown(path, owner, follow=False)


def _chown(path: Path, owner: Owner, *, follow: bool) -> None:
    """Chown one path, reporting a failure as the step's own error.

    Raises:
        console.LogsError: When either name does not resolve, or the change is
            refused.
    """
    try:
        shutil.chown(path, owner.user, owner.group, follow_symlinks=follow)
    except LookupError as error:
        raise console.LogsError(
            f"unknown log owner {owner.user}:{owner.group}"
        ) from error
    except OSError as error:
        raise console.LogsError(
            f"cannot chown {path} to {owner.user}:{owner.group}: {error}"
        ) from error

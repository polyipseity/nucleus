"""``agents``: the POSIX activation steps that converge the shared agent tree.

Four scripts under ``src/scripts/agents/`` did this work. ``symlink-agent-config.sh``
linked every first-level entry of the ``agents`` overlay into ``~/.agents`` and
then bridged ``opencode.jsonc``; ``symlink-pi-agent-config.sh`` seeded Pi's
config, its settings, its bunfig, and its web-search file, then linked the
superpowers extension; ``symlink-superpowers-plugin.sh`` pointed
``<USER root>/plugins/superpowers`` at the pinned checkout Nix fetched; and
``symlink-superpowers-for-opencode.sh`` bridged opencode's plugin onto that same
directory. All four ran only from Home Manager activation, so they converge here
in one command and each keeps its own verb.

The committed skills are not here: :mod:`nucleus.core.skills` owns ``~/.agents/skills``
because the Windows apply converges the same directory, and the fetched ClawHub
half already lives behind ``nucleus-utils skills``.

WHY ``~/.agents/skills`` and ``~/.agents/pi-extensions`` are skipped: skills are
a real directory so ClawHub downloads land outside the tracked tree, and Pi
discovers skills natively, so neither is a first-level link this step owns.

WHY the live checkout rather than the store snapshot Nix passed: the links have
to survive a rebuild, so they point at the resolved checkout, exactly as
``nucleus-utils symlinks seed-writable`` does.
"""

import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from nucleus.core import fs, output, repo, roots, user_overlay
from nucleus.core.output import Printer
from nucleus.core.platform_ import current_host
from nucleus.core.symlinks import (
    ManagedSymlinkError,
    SymlinkFlagError,
    ensure_symlink,
    seed_writable_symlink,
    unprotect_symlink,
)
from nucleus_utils import usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The overlay config directory the shared agent tree is resolved from."""
_AGENTS = "agents"

"""The ``~/.agents`` entries another step owns, so this one leaves them alone."""
_AGENTS_SKIPS = frozenset({"pi-extensions", "skills"})

"""The overlay config directory holding the opencode config."""
_OPENCODE = "opencode"

"""The opencode config file this step bridges."""
_OPENCODE_FILE = "opencode.jsonc"

"""The advice for a real path an overlay link finds where a link belongs.

Nothing of a real entry can be recovered from the repository, so the only correct
repair is to merge the wanted content into the source entry first.
"""
_MERGE_ADVICE = (
    "merge any wanted content into the source entry and remove it, then re-run apply"
)

"""The advice for a real path the opencode bridge finds where a link belongs."""
_BRIDGE_ADVICE = "remove or back it up, then re-run apply"

"""The ``src/users/default/pi`` entries the Pi seed links inside ``~/.pi/agent``."""
_PI_SEEDS: tuple[tuple[str, ...], ...] = (
    ("extensions",),
    ("settings.json",),
    ("npm", "bunfig.toml"),
)

"""The ``src/users/default/pi`` entry that lives in the legacy ``~/.pi`` directory."""
_WEB_SEARCH = "web-search.json"

"""The superpowers tree under the USER root every superpowers link points into."""
_SUPERPOWERS = ("plugins", "superpowers")

"""The Pi extension inside that tree."""
_SUPERPOWERS_PI = (".pi", "extensions", "superpowers.ts")

"""The opencode plugin inside that tree."""
_SUPERPOWERS_OPENCODE = (".opencode", "plugins", "superpowers.js")

"""The directory opencode discovers global plugins under."""
_OPENCODE_PLUGINS = (".opencode", "plugins")


class AgentStepError(RuntimeError):
    """An agent tree step cannot converge, so the activation must stop."""


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``agents`` verb and return its exit code.

    A bare invocation and ``-h``/``--help`` print the verb usage and exit 0, and
    an unknown verb is refused with status 1. A step that cannot finish reports
    why through the F1 grammar and exits 1, which is what the script's ``set -e``
    and its explicit ``die`` calls did.
    """
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.AGENTS)
        return 0
    verb = args[0]
    handler = _HANDLERS.get(verb)
    if handler is None:
        error(f"unknown verb: {verb}")
        sys.stderr.write(usage.AGENTS)
        return 1
    printer = _printer(verb)
    try:
        return handler(args[1:], printer)
    except (
        AgentStepError,
        ManagedSymlinkError,
        OSError,
        SymlinkFlagError,
        user_overlay.ConfigResolveError,
        repo.RepositoryError,
    ) as cause:
        return printer.error(str(cause))


def _sync_config(args: tuple[str, ...], printer: Printer) -> int:
    """Converge ``~/.agents`` onto the overlay and bridge the opencode config.

    Raises:
        AgentStepError: When ``~/.agents`` is occupied by something that is not a
            directory, or the opencode source cannot be resolved.
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    repo_root, user = _arguments(args, 2)
    live = repo.live_root(Path(repo_root))
    home = Path.home()
    directory = home / ".agents"
    _ensure_directory(directory, printer)
    _drop_absent(printer, live, directory, user)
    _converge_overlay(printer, live, directory, user)
    _bridge_opencode(printer, live, home, user)
    return 0


def _sync_pi(args: tuple[str, ...], printer: Printer) -> int:
    """Seed Pi's config from the live checkout and link the superpowers extension.

    Raises:
        ManagedSymlinkError: When the checkout or a seed source cannot be
            resolved, or a real file occupies a seed target.
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    (repo_root,) = _arguments(args, 1)
    # WHY resolved here: a store snapshot is refused before any seed reads it,
    # rather than once per seeded entry.
    repo.live_root(Path(repo_root))
    host = os.environ.get("NUCLEUS_HOST", "")
    pi_dir = Path.home() / ".pi" / "agent"
    if not pi_dir.is_dir():
        fs.ensure_dir(pi_dir)
        printer.say(f"created {pi_dir}")
    for entry in _PI_SEEDS:
        seed_writable_symlink(pi_dir.joinpath(*entry), _pi_source(entry), host)
    # WHY the legacy directory: pi-web-access reads ~/.pi/web-search.json, not
    # ~/.pi/agent/web-search.json. See getWebSearchConfigDir() in pi-web-access
    # utils.ts.
    seed_writable_symlink(
        Path.home() / ".pi" / _WEB_SEARCH, _pi_source((_WEB_SEARCH,)), host
    )
    _link_superpowers_extension(printer, pi_dir / "extensions" / "superpowers.ts")
    return 0


def _link_superpowers(args: tuple[str, ...], printer: Printer) -> int:
    """Point the USER root's superpowers checkout link at the pinned source.

    Raises:
        AgentStepError: When a real path occupies the link, which an apply must
            not replace: the link has to stay a link for the two bridges to read.
    """
    (source_text,) = _arguments(args, 1)
    source = Path(source_text)
    target = roots.user_root(current_host()).joinpath(*_SUPERPOWERS)
    if target.is_symlink() and str(target.readlink()) == str(source):
        printer.say("superpowers symlink already converged; skipping")
        return 0
    if target.exists() and not target.is_symlink():
        raise AgentStepError(
            f"{target} exists and is not a symlink; remove it and re-run apply."
        )
    fs.ensure_dir(target.parent)
    if target.is_symlink():
        target.unlink()
    target.symlink_to(source)
    printer.say(f"superpowers symlinked to {source}")
    return 0


def _link_superpowers_opencode(args: tuple[str, ...], printer: Printer) -> int:
    """Bridge opencode's global plugin directory onto the superpowers checkout.

    The plugin is read through the USER root's checkout link, so an absent
    checkout is a skip rather than a failure: the checkout arrives from its own
    activation step, and a missing plugin is not a failed system state.

    Raises:
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    _arguments(args, 0)
    plugin = roots.user_root(current_host()).joinpath(
        *_SUPERPOWERS, *_SUPERPOWERS_OPENCODE
    )
    directory = Path.home().joinpath(*_OPENCODE_PLUGINS)
    link = directory / "superpowers"
    if not directory.is_dir():
        fs.ensure_dir(directory)
        printer.say(f"created {directory}")
    if link.is_symlink():
        if str(link.readlink()) != str(plugin):
            unprotect_symlink(printer.command, link)
            link.unlink()
    elif link.exists():
        printer.warn(f"{link} exists and is not a managed symlink; skipping")
    if not link.exists() and not link.is_symlink() and plugin.exists():
        link.symlink_to(plugin)
        printer.say(f"linked {link} -> {plugin}")
    return 0


def _ensure_directory(directory: Path, printer: Printer) -> None:
    """Create ``directory``, refusing anything else that occupies the path.

    Raises:
        AgentStepError: When the path exists as a file or a dangling link.
    """
    if directory.is_dir():
        return
    if directory.exists() or directory.is_symlink():
        raise AgentStepError(
            f"{directory} exists but is not a directory; remove it and re-run apply."
        )
    directory.mkdir()
    printer.say(f"created {directory}")


def _drop_absent(printer: Printer, live: Path, directory: Path, user: str) -> None:
    """Remove each link that points into an overlay agents tree at a gone entry.

    A link is stale when its target sits under the user's overlay agents
    directory, or the default one, and no longer exists. A broken link whose
    target is anywhere else is left alone: the user may have made it.

    WHY the target decides rather than a resolver lookup: the resolver only
    answers for an entry that still exists, so asking it about a removed entry
    fails and no stale link could ever be named. The original asked the resolver
    and suppressed that failure, which left the cleanup unreachable.

    Raises:
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    roots = (
        live / "src" / "users" / user / _AGENTS,
        live / "src" / "users" / "default" / _AGENTS,
    )
    for child in sorted(directory.iterdir()):
        if not child.is_symlink() or child.name in _AGENTS_SKIPS:
            continue
        target = child.readlink()
        if not any(_is_under(target, root) for root in roots):
            continue
        if target.exists() or target.is_symlink():
            continue
        unprotect_symlink(printer.command, child)
        child.unlink()
        printer.say(f"removed stale symlink for {child.name} (source removed)")


def _is_under(target: Path, root: Path) -> bool:
    """Answer whether ``target`` sits directly below ``root``."""
    return target.parent == root


def _converge_overlay(printer: Printer, live: Path, directory: Path, user: str) -> None:
    """Link each directory entry of the ``agents`` overlay into ``~/.agents``.

    Only directories are bridged: a first-level file belongs to a config this
    step does not own, and linking it would deploy something no consumer reads.

    Raises:
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
        user_overlay.ConfigResolveError: When a listed entry cannot be resolved.
    """
    for name in user_overlay.user_config_first_level_entry_list(user, _AGENTS, live):
        if name in _AGENTS_SKIPS:
            continue
        source = user_overlay.resolve_user_config_first_level_entry(
            user, _AGENTS, name, live
        )
        if not source.is_dir():
            continue
        link = directory / name
        existed = link.is_symlink()
        if ensure_symlink(printer.command, source, link, advice=_MERGE_ADVICE):
            printer.say(f"{'updated' if existed else 'linked'} {link} -> {source}")


def _bridge_opencode(printer: Printer, live: Path, home: Path, user: str) -> None:
    """Point ``~/.config/opencode/opencode.jsonc`` at the user's overlay file.

    WHY resolved rather than deployed by ``mkOutOfStoreSymlink``: the link has to
    survive the repository path changing between rebuilds, so it names the live
    checkout rather than a store path.

    Raises:
        AgentStepError: When the overlay has no ``opencode.jsonc`` for this user.
        ManagedSymlinkError: When a real path occupies the link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    directory = home / ".config" / "opencode"
    fs.ensure_dir(directory)
    try:
        source = user_overlay.resolve_user_config_file(
            user, _OPENCODE, _OPENCODE_FILE, live
        )
    except user_overlay.ConfigResolveError as cause:
        raise AgentStepError(
            f"cannot resolve the opencode.jsonc overlay source for user '{user}': "
            f"checked src/users/{user}/{_OPENCODE}/{_OPENCODE_FILE} and "
            f"src/users/default/{_OPENCODE}/{_OPENCODE_FILE}"
        ) from cause
    link = directory / _OPENCODE_FILE
    if ensure_symlink(printer.command, source, link, advice=_BRIDGE_ADVICE):
        printer.say(f"linked {link}")


def _pi_source(entry: tuple[str, ...]) -> str:
    """Return the repository path, relative to the checkout, of one Pi entry."""
    return str(Path("src", "users", "default", "pi", *entry))


def _link_superpowers_extension(printer: Printer, link: Path) -> None:
    """Link Pi's superpowers extension onto the USER root checkout link.

    A path that is not a managed symlink is reported and left alone, because this
    step must not overwrite something the user put there. An absent checkout is a
    skip: the plugin arrives from its own activation step.

    Raises:
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    source = roots.user_root(current_host()).joinpath(*_SUPERPOWERS, *_SUPERPOWERS_PI)
    if link.is_symlink():
        if str(link.readlink()) != str(source):
            unprotect_symlink(printer.command, link)
            link.unlink()
    elif link.exists():
        printer.warn(f"{link} exists and is not a managed symlink; skipping")
    if not link.exists() and not link.is_symlink() and source.exists():
        link.symlink_to(source)
        printer.say(f"linked {link} -> {source}")


def _arguments(args: tuple[str, ...], count: int) -> tuple[str, ...]:
    """Return exactly ``count`` arguments, or report the usage.

    Raises:
        AgentStepError: When the count differs, so a verb never half-converges.
    """
    if len(args) != count:
        raise AgentStepError(usage.AGENTS.strip().splitlines()[0])
    return args


def _printer(verb: str) -> Printer:
    """Return the F1 printer every line of ``verb`` is written through."""
    return Printer(
        command=verb,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


"""The verbs this command dispatches, keyed by the token a caller writes."""
_HANDLERS: Mapping[str, Callable[[tuple[str, ...], Printer], int]] = {
    "link-superpowers": _link_superpowers,
    "link-superpowers-opencode": _link_superpowers_opencode,
    "sync-config": _sync_config,
    "sync-pi": _sync_pi,
}

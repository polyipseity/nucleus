"""``agents``: the POSIX activation steps that converge the shared agent tree.

The four verbs converge the tree from Home Manager activation: ``sync-config`` links
every first-level entry of the ``agents`` overlay into ``~/.agents`` and bridges
``opencode.jsonc``; ``sync-pi`` seeds Pi's config, its settings, its bunfig, and
its web-search file, then links the superpowers extension;
``link-superpowers`` points ``<USER root>/plugins/superpowers`` at the pinned
checkout Nix fetched; and ``link-superpowers-opencode`` bridges opencode's plugin
onto that same directory.

The committed skills are not here: :mod:`nucleus.core.skills` owns ``~/.agents/skills``
because the Windows apply converges the same directory, and the fetched ClawHub
half already lives behind ``nucleus utils skills``.

WHY ``~/.agents/skills`` and ``~/.agents/pi-extensions`` are skipped: skills are
a real directory so ClawHub downloads land outside the tracked tree, and Pi
discovers skills natively, so neither is a first-level link this step owns.

WHY the live checkout rather than the store snapshot Nix passed: the links have
to survive a rebuild, so they point at the resolved checkout, exactly as
``nucleus utils symlinks seed-writable`` does.
"""

import os
import sys
from pathlib import Path

from nucleus.core import cli as core_cli
from nucleus.core import fs, output, repo, roots, user_overlay
from nucleus.core.cli import Parsed
from nucleus.core.output import Printer
from nucleus.core.platform_ import current_host
from nucleus.core.symlinks import (
    ManagedLinkSource,
    ManagedSymlinkError,
    SymlinkFlagError,
    converge_overlay_links,
    ensure_symlink,
    remove_stale_links,
    seed_writable_symlink,
    unprotect_symlink,
)
from nucleus_utils.spec import require_action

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


def run(parsed: Parsed) -> int:
    """Dispatch one ``agents`` verb from the parsed invocation."""
    verb = require_action(
        parsed,
        ("sync-config", "sync-pi", "link-superpowers", "link-superpowers-opencode"),
    )
    printer = _printer(verb)
    try:
        if verb == "sync-config":
            return _sync_config(parsed, printer)
        if verb == "sync-pi":
            return _sync_pi(parsed, printer)
        if verb == "link-superpowers":
            return _link_superpowers(parsed, printer)
        if verb == "link-superpowers-opencode":
            return _link_superpowers_opencode(printer)
        raise RuntimeError(f"unexpected agents command {verb}")
    except (
        AgentStepError,
        ManagedSymlinkError,
        OSError,
        SymlinkFlagError,
        user_overlay.ConfigResolveError,
        repo.RepositoryError,
    ) as cause:
        return printer.error(str(cause))


def _sync_config(parsed: Parsed, printer: Printer) -> int:
    """Converge ``~/.agents`` onto the overlay and bridge the opencode config.

    Raises:
        AgentStepError: When ``~/.agents`` is occupied by something that is not a
            directory, or the opencode source cannot be resolved.
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    live = repo.live_root(Path(core_cli.value(parsed, "repo_root")))
    user = core_cli.value(parsed, "user")
    home = Path.home()
    directory = home / ".agents"
    _ensure_directory(directory, printer)
    # WHY the target decides rather than a resolver lookup: the resolver only
    # answers for an entry that still exists, so asking it about a removed entry
    # fails and no stale link could ever be named.
    remove_stale_links(
        printer.command,
        directory,
        sources=(
            ManagedLinkSource(live / "src" / "users" / user / _AGENTS),
            ManagedLinkSource(live / "src" / "users" / "default" / _AGENTS),
        ),
        skips=_AGENTS_SKIPS,
        report=printer.say,
    )
    # WHY directories only: a first-level file belongs to a config this step does
    # not own, and linking it would deploy something no consumer reads.
    converge_overlay_links(
        printer.command,
        directory,
        user=user,
        config=_AGENTS,
        root=live,
        advice=_MERGE_ADVICE,
        directories_only=True,
        skips=_AGENTS_SKIPS,
        report=printer.say,
    )
    _bridge_opencode(printer, live, home, user)
    return 0


def _sync_pi(parsed: Parsed, printer: Printer) -> int:
    """Seed Pi's config from the live checkout and link the superpowers extension.

    Raises:
        AgentStepError: When the pinned checkout is present but does not carry the
            superpowers extension.
        ManagedSymlinkError: When the checkout or a seed source cannot be
            resolved, or a real file occupies a seed target.
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    # WHY resolved here: a store snapshot is refused before any seed reads it,
    # rather than once per seeded entry.
    repo.live_root(Path(core_cli.value(parsed, "repo_root")))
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


def _link_superpowers(parsed: Parsed, printer: Printer) -> int:
    """Point the USER root's superpowers checkout link at the pinned source.

    Raises:
        AgentStepError: When a real path occupies the link, which an apply must
            not replace: the link has to stay a link for the two bridges to read.
    """
    source = Path(core_cli.value(parsed, "source"))
    target = roots.user_root(current_host()).joinpath(*_SUPERPOWERS)
    # WHY the resolve: Windows reports a link's absolute target in its
    # extended-length form, so the stored text never equals the source there.
    if target.is_symlink() and target.resolve() == source.resolve():
        printer.say("superpowers symlink already converged, skipping")
        return 0
    if target.exists() and not target.is_symlink():
        raise AgentStepError(
            f"{target} exists and is not a symlink, remove it and re-run apply."
        )
    fs.ensure_dir(target.parent)
    if target.is_symlink():
        target.unlink()
    target.symlink_to(source)
    printer.say(f"superpowers symlinked to {source}")
    return 0


def _link_superpowers_opencode(printer: Printer) -> int:
    """Bridge opencode's global plugin directory onto the superpowers checkout.

    The plugin is read through the USER root's checkout link, so an absent
    checkout is a skip rather than a failure: the checkout arrives from its own
    activation step. A checkout that is there but carries no plugin is a
    different state: the pin moved, so the bridge would go silent.

    Raises:
        AgentStepError: When the checkout is present but lacks the plugin.
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    plugin = roots.user_root(current_host()).joinpath(
        *_SUPERPOWERS, *_SUPERPOWERS_OPENCODE
    )
    directory = Path.home().joinpath(*_OPENCODE_PLUGINS)
    link = directory / "superpowers"
    if not directory.is_dir():
        fs.ensure_dir(directory)
        printer.say(f"created {directory}")
    if link.is_symlink():
        # WHY the resolve: see ``_link_superpowers``.
        if link.resolve() != plugin.resolve():
            unprotect_symlink(printer.command, link)
            link.unlink()
    elif link.exists():
        printer.warn(f"{link} exists and is not a managed symlink, skipping")
    if link.exists() or link.is_symlink():
        return 0
    if _checkout_carries(plugin, _SUPERPOWERS_OPENCODE):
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
            f"{directory} exists but is not a directory, remove it and re-run apply."
        )
    directory.mkdir()
    printer.say(f"created {directory}")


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
    """Return the repository path, relative to the checkout, of one Pi entry.

    WHY ``as_posix``: a repo-relative path is spelled with ``/`` on every host,
    so a Windows caller must not read the backslashes ``str(WindowsPath)``
    answers with. The seed validates with :class:`PurePosixPath` for that reason,
    and the check that reports these paths reads them verbatim.
    """
    return Path("src", "users", "default", "pi", *entry).as_posix()


def _link_superpowers_extension(printer: Printer, link: Path) -> None:
    """Link Pi's superpowers extension onto the USER root checkout link.

    A path that is not a managed symlink is reported and left alone, because this
    step must not overwrite something the user put there. An absent checkout is a
    skip: the plugin arrives from its own activation step.

    Raises:
        AgentStepError: When the checkout is present but lacks the extension.
        SymlinkFlagError: When clearing a stale link's flag is refused.
    """
    source = roots.user_root(current_host()).joinpath(*_SUPERPOWERS, *_SUPERPOWERS_PI)
    if link.is_symlink():
        # WHY the resolve: see ``_link_superpowers``.
        if link.resolve() != source.resolve():
            unprotect_symlink(printer.command, link)
            link.unlink()
    elif link.exists():
        printer.warn(f"{link} exists and is not a managed symlink, skipping")
    if link.exists() or link.is_symlink():
        return
    if _checkout_carries(source, _SUPERPOWERS_PI):
        link.symlink_to(source)
        printer.say(f"linked {link} -> {source}")


def _checkout_carries(source: Path, subpath: tuple[str, ...]) -> bool:
    """Answer whether the pinned path ``source`` is there to link.

    An absent checkout answers ``False``: it arrives from its own activation step,
    so a bootstrap run has nothing to link yet. A checkout that is present but
    lacks ``subpath`` raises instead, because a bumped pin would otherwise carry
    the link off with it and leave the consumer silently disabled.

    Raises:
        AgentStepError: When the checkout is present and does not carry ``subpath``.
    """
    if source.exists():
        return True
    checkout = source
    for _segment in subpath:
        checkout = checkout.parent
    if not checkout.is_dir():
        return False
    raise AgentStepError(
        f"{checkout} does not carry {Path(*subpath).as_posix()}, "
        "the pinned superpowers revision is missing it"
    )


def _printer(verb: str) -> Printer:
    """Return the F1 printer every line of ``verb`` is written through."""
    return Printer(
        command=verb,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

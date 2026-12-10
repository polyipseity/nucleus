"""``editors``: converging an editor's managed config onto the live checkout.

``symlink-vscode-config.sh`` ran after ``linkGeneration`` for the stable and the
insiders channel. It resolved each overlay source with the shared user-config
resolver, linked the files and directories, and merge-copied
``chatLanguageModels.json`` so per-machine entries survive activation. This
module keeps that order, the Copilot memories alias, and the merge rule.

``symlink-cursor-config.sh`` bridged ``~/.cursor/`` onto the shared ``~/.agents/``
tree and onto the per-user ``cursor`` overlay, then linked the IDE
``settings.json`` into the Cursor User directory. Three link classes run in that
order: the shared bridges, the overlay entries the bridges do not own, and the
IDE settings file that the overlay owns but ``~/.cursor`` must not receive.

WHY the chatLanguageModels copy: VS Code adds per-machine Ollama entries to that
file, so a symlink would hide them. The merge refreshes every repo entry by name
and appends the repo entries the file does not have yet.
"""

import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import fs, jsonio, repo, user_overlay
from nucleus.core.jsonio import JSON
from nucleus.core.symlinks import (
    ManagedSymlinkError,
    SymlinkFlagError,
    ensure_symlink,
    unprotect_symlink,
)
from nucleus_utils import usage
from nucleus_utils.console import error, say, warn

"""Public API of this module."""
__all__ = ("run",)

"""The context every VS Code line this verb writes carries."""
_VSCODE_LABEL = "VS Code"

"""The context every Cursor line this verb writes carries."""
_CURSOR_LABEL = "cursor-config"

"""The root prefix a caller must never deploy links into."""
_STORE_PREFIX = "/nix/store/"

"""The overlay config directory the VS Code sources live under."""
_VSCODE = "vscode"

"""The overlay config directory the Cursor sources live under."""
_CURSOR = "cursor"

"""The options :func:`run` accepts for ``sync-vscode``, each taking one value."""
_OPTIONS = (
    "--chat-language-models",
    "--insiders-base",
    "--keybindings",
    "--repo-root",
    "--stable-base",
    "--user",
)

"""The options :func:`run` accepts for ``sync-cursor``, each taking one value."""
_CURSOR_OPTIONS = ("--repo-root", "--user")

"""The advice for a real path the Cursor bridges find where a link belongs."""
_CURSOR_REMOVE = "remove it and re-run apply"

"""The advice for a real path the Cursor overlay find where a link belongs.

Nothing of a real overlay entry can be recovered from the repo, so the only
correct repair is to merge the wanted content into the source entry first.
"""
_CURSOR_MERGE = (
    "merge any wanted content into the source entry and remove it, then re-run apply"
)

"""The shared-agents to Cursor mapping, as source name, source suffix, target
name, and target suffix.

The shared tree names a file by its consumer (``.instructions.md``,
``.agent.md``, ``.prompt.md``) and Cursor names it by extension, so each bridge
rewrites the basename with the target suffix.
"""
_MAPPED_LINKS = (
    ("instructions", ".instructions.md", "rules", ".mdc"),
    ("agents", ".agent.md", "agents", ".md"),
    ("prompts", ".prompt.md", "commands", ".md"),
)

"""The ``~/.cursor`` entries the bridges and the IDE settings link own.

The overlay must not also deploy these; the bridges are the only writer.
"""
_OVERLAY_SKIPS = frozenset({"agents", "commands", "rules", "settings.json", "skills"})


class _MergeError(Exception):
    """A chatLanguageModels document that cannot be merged by name."""


class _CursorError(Exception):
    """A Cursor link class cannot run on this host or in this home."""


@dataclass(frozen=True, slots=True)
class _Request:
    """Everything one convergence pass needs, already narrowed."""

    repo_root: Path
    user: str
    stable_base: Path
    insiders_base: Path
    keybindings: str
    chat_language_models: str


@dataclass(frozen=True, slots=True)
class _CursorRequest:
    """Everything one Cursor bridge pass needs, already narrowed."""

    repo_root: Path
    user: str


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``editors`` verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.EDITORS)
        return 0
    if args[0] == "sync-vscode":
        request = _parse(args[1:])
        if request is None:
            return 1
        return _converge_vscode(request)
    if args[0] == "sync-cursor":
        cursor = _parse_cursor(args[1:])
        if cursor is None:
            return 1
        return _converge_cursor(cursor)
    error(f"unknown verb: {args[0]}")
    sys.stderr.write(usage.EDITORS)
    return 1


def _converge_vscode(request: _Request) -> int:
    """Run one VS Code pass, reporting any failure and returning its exit code."""
    try:
        _sync(request)
    except (
        ManagedSymlinkError,
        OSError,
        SymlinkFlagError,
        user_overlay.ConfigResolveError,
        repo.RepositoryError,
    ) as cause:
        error(str(cause))
        return 1
    return 0


def _converge_cursor(request: _CursorRequest) -> int:
    """Run one Cursor pass, reporting any failure and returning its exit code."""
    try:
        _sync_cursor(request)
    except (
        _CursorError,
        ManagedSymlinkError,
        OSError,
        SymlinkFlagError,
        user_overlay.ConfigResolveError,
        repo.RepositoryError,
    ) as cause:
        error(str(cause))
        return 1
    return 0


def _parse(args: Sequence[str]) -> _Request | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values = _values(args, _OPTIONS)
    if values is None:
        return None
    return _Request(
        repo_root=Path(values["--repo-root"]),
        user=values["--user"],
        stable_base=Path(values["--stable-base"]),
        insiders_base=Path(values["--insiders-base"]),
        keybindings=values["--keybindings"],
        chat_language_models=values["--chat-language-models"],
    )


def _parse_cursor(args: Sequence[str]) -> _CursorRequest | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values = _values(args, _CURSOR_OPTIONS)
    if values is None:
        return None
    return _CursorRequest(
        repo_root=Path(values["--repo-root"]),
        user=values["--user"],
    )


def _values(args: Sequence[str], options: Sequence[str]) -> dict[str, str] | None:
    """Read every ``options`` entry as a ``--name value`` pair.

    Returns ``None`` after reporting the first unknown or missing option, so a
    verb never converges a partial request.
    """
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token not in options or index + 1 >= len(args):
            error(f"unknown option: {token}")
            sys.stderr.write(usage.EDITORS)
            return None
        values[token] = args[index + 1]
        index += 2
    for option in options:
        if option not in values:
            error(f"missing option: {option}")
            sys.stderr.write(usage.EDITORS)
            return None
    return values


def _sync(request: _Request) -> None:
    """Resolve every source once, then converge both channels in the shell's order."""
    root = _live_root(request.repo_root)
    settings = _file(request.user, _VSCODE, "settings.json", root)
    mcp = _file(request.user, _VSCODE, "mcp.json", root)
    tasks = _file(request.user, _VSCODE, "tasks.json", root)
    keybindings = _file(request.user, _VSCODE, request.keybindings, root)
    chat_language_models = _file(
        request.user, _VSCODE, request.chat_language_models, root
    )
    snippets = _entry(request.user, _VSCODE, "snippets", root)
    prompts = _entry(request.user, _VSCODE, "prompts", root)
    profiles = _optional_entry(request.user, _VSCODE, "profiles", root)
    copilot_memories = _entry(request.user, _VSCODE, "copilot-memories", root)
    for base in (request.stable_base, request.insiders_base):
        ensure_symlink(_VSCODE_LABEL, settings, base / "settings.json")
        ensure_symlink(_VSCODE_LABEL, keybindings, base / "keybindings.json")
        _merge_chat_language_models(
            base / "chatLanguageModels.json", chat_language_models
        )
        ensure_symlink(_VSCODE_LABEL, mcp, base / "mcp.json")
        ensure_symlink(_VSCODE_LABEL, tasks, base / "tasks.json")
        ensure_symlink(_VSCODE_LABEL, snippets, base / "snippets")
        ensure_symlink(_VSCODE_LABEL, prompts, base / "prompts")
        if profiles is not None:
            ensure_symlink(_VSCODE_LABEL, profiles, base / "profiles")
        # WHY the deep path: Copilot Chat keeps memories under a per-extension
        # subpath, and the flat alias keeps the directory easy to navigate.
        ensure_symlink(
            _VSCODE_LABEL,
            copilot_memories,
            base / "globalStorage" / "github.copilot-chat" / "memory-tool" / "memories",
        )


def _sync_cursor(request: _CursorRequest) -> None:
    """Converge the shared bridges, the overlay entries, and the IDE settings.

    The shared tree is required: every bridge reads it, so its absence is a
    failed activation step rather than a skipped one.

    Raises:
        _CursorError: When the shared agents tree is absent, or a directory that
            must be real is a symlink.
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
        user_overlay.ConfigResolveError: When an overlay source is missing.
    """
    root = _live_root(request.repo_root)
    home = Path.home()
    agents = home / ".agents"
    cursor = home / ".cursor"
    if not agents.is_dir():
        raise _CursorError(f"{agents} not found; run symlink-agent-config first.")
    _ensure_cursor_dir(cursor)
    _link(agents / "skills", cursor / "skills", _CURSOR_REMOVE)
    for source_name, source_suffix, target_name, target_suffix in _MAPPED_LINKS:
        _converge_mapped(
            agents / source_name, source_suffix, cursor / target_name, target_suffix
        )
    _converge_overlay(request.user, root, cursor)
    _link_ide_settings(request.user, root)


def _ensure_cursor_dir(directory: Path) -> None:
    """Create ``~/.cursor``, or refuse anything else occupying that path.

    Raises:
        _CursorError: When the path exists as a file or a dangling link, which an
            apply cannot replace without destroying something the user made.
    """
    if directory.is_dir():
        return
    if directory.exists() or directory.is_symlink():
        raise _CursorError(
            f"{directory} exists but is not a directory; remove it and re-run apply."
        )
    directory.mkdir()
    say(f"created {directory}")


def _ensure_real_dir(directory: Path) -> None:
    """Create ``directory``, refusing a symlink where a real directory belongs.

    WHY: the mapped bridges own every file in these directories, so a symlink
    would make an apply write through into whatever it points at.

    Raises:
        _CursorError: When the path is a symlink.
    """
    if directory.is_symlink():
        raise _CursorError(
            f"{directory} is a symlink; expected a real directory for managed file symlinks."
        )
    if not directory.is_dir():
        directory.mkdir()
        say(f"created {directory}")


def _link(source: Path, link: Path, advice: str) -> None:
    """Point ``link`` at ``source``, reporting only when it wrote.

    Raises:
        ManagedSymlinkError: When an unmanaged path occupies ``link``.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    if ensure_symlink(_CURSOR_LABEL, source, link, advice=advice):
        say(f"linked {link} -> {source}")


def _converge_mapped(
    source_dir: Path, source_suffix: str, target_dir: Path, target_suffix: str
) -> None:
    """Link each ``source_suffix`` file under its new name, then drop the gone ones.

    Raises:
        _CursorError: When the target directory is a symlink.
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    _ensure_real_dir(target_dir)
    if source_dir.is_dir():
        for source in sorted(source_dir.glob(f"*{source_suffix}")):
            if not source.is_file():
                continue
            stem = source.name[: -len(source_suffix)]
            _link(source, target_dir / f"{stem}{target_suffix}", _CURSOR_REMOVE)
    _remove_stale_mapped(source_dir, source_suffix, target_dir)


def _remove_stale_mapped(
    source_dir: Path, source_suffix: str, target_dir: Path
) -> None:
    """Drop every mapped link whose source file is gone.

    Raises:
        SymlinkFlagError: When a stale link's flag cannot be cleared.
    """
    for link in sorted(target_dir.iterdir()):
        if not link.is_symlink():
            continue
        source = link.readlink()
        if source.parent != source_dir or not source.name.endswith(source_suffix):
            continue
        if source.is_file():
            continue
        unprotect_symlink(_CURSOR_LABEL, link)
        link.unlink()
        say(f"removed stale symlink {link.name} (source removed)")


def _converge_overlay(user: str, root: Path, directory: Path) -> None:
    """Link every overlay first-level entry the bridges do not own.

    Raises:
        ManagedSymlinkError: When an unmanaged path occupies a link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
        user_overlay.ConfigResolveError: When a listed entry cannot be resolved.
    """
    for name in user_overlay.user_config_first_level_entry_list(user, _CURSOR, root):
        if name in _OVERLAY_SKIPS:
            continue
        source = user_overlay.resolve_user_config_first_level_entry(
            user, _CURSOR, name, root
        )
        _link(source, directory / name, _CURSOR_MERGE)


def _link_ide_settings(user: str, root: Path) -> None:
    """Point the Cursor IDE ``settings.json`` at the user's overlay.

    WHY ``~/.cursor`` does not receive it: the CLI-side directory and the IDE
    User directory are separate config homes, and only the IDE one reads it.

    Raises:
        ManagedSymlinkError: When an unmanaged path occupies the link.
        SymlinkFlagError: When a stale link's flag cannot be cleared.
        user_overlay.ConfigResolveError: When the overlay has no settings.json.
        _CursorError: When the platform has no known Cursor User directory.
    """
    # WHY method 1 (writable symlink): the IDE writes this file, and a repo
    # edit must take effect without a rebuild.
    settings = _file(user, _CURSOR, "settings.json", root)
    ensure_symlink(_CURSOR_LABEL, settings, _ide_user_dir() / "settings.json")


def _ide_user_dir() -> Path:
    """Return the Cursor User directory the IDE on this platform reads.

    Raises:
        _CursorError: When the platform is neither Darwin nor Linux, rather than
            deploying the settings link somewhere the IDE never reads.
    """
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Cursor" / "User"
    if sys.platform.startswith("linux"):
        return home / ".config" / "Cursor" / "User"
    raise _CursorError(
        f"unsupported platform for the Cursor IDE settings symlink: {sys.platform}"
    )


def _live_root(hint: Path) -> Path:
    """Return the live checkout, ignoring a store snapshot the caller passed.

    WHY: the resolvers link into the live checkout, never the store snapshot Nix
    passed, so the root is resolved once here rather than per overlay entry.
    """
    if str(hint) and not str(hint).startswith(_STORE_PREFIX):
        os.environ["NUCLEUS_REPO_ROOT"] = str(hint)
    return repo.repository_root()


def _file(user: str, config: str, relative: str, root: Path) -> Path:
    """Return the overlay file ``relative`` selects for ``user``."""
    return user_overlay.resolve_user_config_file(user, config, relative, root)


def _entry(user: str, config: str, name: str, root: Path) -> Path:
    """Return the overlay first-level entry ``name`` selects for ``user``."""
    return user_overlay.resolve_user_config_first_level_entry(user, config, name, root)


def _optional_entry(user: str, config: str, name: str, root: Path) -> Path | None:
    """Return the entry when the user has one, or ``None`` when they do not.

    A user without a ``profiles`` overlay is the normal case, so its absence is
    skipped instead of reported.
    """
    try:
        return _entry(user, config, name, root)
    except user_overlay.ConfigResolveError:
        return None


def _merge_chat_language_models(link: Path, source: Path) -> None:
    """Refresh the repo entries of ``link`` by name, keeping machine-added ones."""
    if link.is_symlink():
        unprotect_symlink(_VSCODE_LABEL, link)
        link.unlink()
    if link.is_file() and link.stat().st_size > 0:
        _merge_into(link, source)
        return
    fs.write_text_atomic(link, source.read_text(encoding="utf-8"))


def _merge_into(link: Path, source: Path) -> None:
    """Merge ``source`` into ``link``, replacing it when it is not JSON at all."""
    try:
        existing: JSON = jsonio.loads(
            link.read_text(encoding="utf-8"), source=str(link)
        )
    except ValueError:
        warn(f"existing {link} is not valid JSON; replacing from repo source.")
        fs.write_text_atomic(link, source.read_text(encoding="utf-8"))
        return
    try:
        incoming: JSON = jsonio.loads(
            source.read_text(encoding="utf-8"), source=str(source)
        )
        merged = _merged(existing, incoming)
    except (ValueError, _MergeError) as cause:
        # WHY keep the file: the machine's own entries cannot be recovered from
        # the repo, so a merge that cannot be computed leaves the file untouched.
        warn(f"JSON merge failed for {link}, keeping existing.")
        sys.stderr.write(f"{cause}\n")
        return
    fs.write_text_atomic(link, f"{json.dumps(merged, ensure_ascii=False, indent=2)}\n")


def _merged(existing: JSON, incoming: JSON) -> list[JSON]:
    """Return ``existing`` with every ``incoming`` entry set by name.

    An entry the file already has is replaced in place, so its position is kept;
    an entry it lacks is appended. This is the ``jq`` reduce the shell ran,
    including its treatment of a row that carries no name.

    Raises:
        _MergeError: When either document is not a JSON array.
    """
    if not isinstance(existing, list) or not isinstance(incoming, list):
        raise _MergeError("both chatLanguageModels documents must be JSON arrays")
    merged = list(existing)
    for item in incoming:
        name = _name(item)
        index = _index_of(merged, name)
        if index is None:
            merged.append(item)
        else:
            merged[index] = item
    return merged


def _name(item: JSON) -> str | None:
    """Return the ``name`` an entry carries, or ``None`` as ``jq`` reads it."""
    if not isinstance(item, Mapping):
        return None
    value = cast("Mapping[str, JSON]", item).get("name")
    return value if isinstance(value, str) else None


def _index_of(rows: Sequence[JSON], name: str | None) -> int | None:
    """Return the position of ``rows`` already carrying ``name``."""
    for index, row in enumerate(rows):
        if _name(row) == name:
            return index
    return None

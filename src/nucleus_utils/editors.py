"""``editors``: converging VS Code's managed config onto the live checkout.

``symlink-vscode-config.sh`` ran after ``linkGeneration`` for the stable and the
insiders channel. It resolved each overlay source with the shared user-config
resolver, linked the files and directories, and merge-copied
``chatLanguageModels.json`` so per-machine entries survive activation. This
module keeps that order, the Copilot memories alias, and the merge rule.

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
from nucleus_utils.console import error, warn

"""Public API of this module."""
__all__ = ("run",)

"""The context every line this verb writes carries."""
_LABEL = "VS Code"

"""The root prefix a caller must never deploy links into."""
_STORE_PREFIX = "/nix/store/"

"""The overlay config directory the VS Code sources live under."""
_CONFIG = "vscode"

"""The options :func:`run` accepts, each taking one value."""
_OPTIONS = (
    "--chat-language-models",
    "--insiders-base",
    "--keybindings",
    "--repo-root",
    "--stable-base",
    "--user",
)


class _MergeError(Exception):
    """A chatLanguageModels document that cannot be merged by name."""


@dataclass(frozen=True, slots=True)
class _Request:
    """Everything one convergence pass needs, already narrowed."""

    repo_root: Path
    user: str
    stable_base: Path
    insiders_base: Path
    keybindings: str
    chat_language_models: str


def run(args: tuple[str, ...]) -> int:
    """Dispatch one ``editors`` verb and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.EDITORS)
        return 0
    if args[0] != "sync-vscode":
        error(f"unknown verb: {args[0]}")
        sys.stderr.write(usage.EDITORS)
        return 1
    request = _parse(args[1:])
    if request is None:
        return 1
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


def _parse(args: Sequence[str]) -> _Request | None:
    """Return the request ``args`` name, or ``None`` after reporting a bad one."""
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token not in _OPTIONS or index + 1 >= len(args):
            error(f"unknown option: {token}")
            sys.stderr.write(usage.EDITORS)
            return None
        values[token] = args[index + 1]
        index += 2
    for option in _OPTIONS:
        if option not in values:
            error(f"missing option: {option}")
            sys.stderr.write(usage.EDITORS)
            return None
    return _Request(
        repo_root=Path(values["--repo-root"]),
        user=values["--user"],
        stable_base=Path(values["--stable-base"]),
        insiders_base=Path(values["--insiders-base"]),
        keybindings=values["--keybindings"],
        chat_language_models=values["--chat-language-models"],
    )


def _sync(request: _Request) -> None:
    """Resolve every source once, then converge both channels in the shell's order."""
    root = _live_root(request.repo_root)
    settings = _file(request, "settings.json", root)
    mcp = _file(request, "mcp.json", root)
    tasks = _file(request, "tasks.json", root)
    keybindings = _file(request, request.keybindings, root)
    chat_language_models = _file(request, request.chat_language_models, root)
    snippets = _entry(request, "snippets", root)
    prompts = _entry(request, "prompts", root)
    profiles = _optional_entry(request, "profiles", root)
    copilot_memories = _entry(request, "copilot-memories", root)
    for base in (request.stable_base, request.insiders_base):
        ensure_symlink(_LABEL, settings, base / "settings.json")
        ensure_symlink(_LABEL, keybindings, base / "keybindings.json")
        _merge_chat_language_models(
            base / "chatLanguageModels.json", chat_language_models
        )
        ensure_symlink(_LABEL, mcp, base / "mcp.json")
        ensure_symlink(_LABEL, tasks, base / "tasks.json")
        ensure_symlink(_LABEL, snippets, base / "snippets")
        ensure_symlink(_LABEL, prompts, base / "prompts")
        if profiles is not None:
            ensure_symlink(_LABEL, profiles, base / "profiles")
        # WHY the deep path: Copilot Chat keeps memories under a per-extension
        # subpath, and the flat alias keeps the directory easy to navigate.
        ensure_symlink(
            _LABEL,
            copilot_memories,
            base / "globalStorage" / "github.copilot-chat" / "memory-tool" / "memories",
        )


def _live_root(hint: Path) -> Path:
    """Return the live checkout, ignoring a store snapshot the caller passed.

    WHY: the resolvers link into the live checkout, never the store snapshot Nix
    passed, so the root is resolved once here rather than per overlay entry.
    """
    if str(hint) and not str(hint).startswith(_STORE_PREFIX):
        os.environ["NUCLEUS_REPO_ROOT"] = str(hint)
    return repo.repository_root()


def _file(request: _Request, relative: str, root: Path) -> Path:
    """Return the overlay file ``relative`` selects for this user."""
    return user_overlay.resolve_user_config_file(request.user, _CONFIG, relative, root)


def _entry(request: _Request, name: str, root: Path) -> Path:
    """Return the overlay first-level entry ``name`` selects for this user."""
    return user_overlay.resolve_user_config_first_level_entry(
        request.user, _CONFIG, name, root
    )


def _optional_entry(request: _Request, name: str, root: Path) -> Path | None:
    """Return the entry when the user has one, or ``None`` when they do not.

    A user without a ``profiles`` overlay is the normal case, so its absence is
    skipped instead of reported.
    """
    try:
        return _entry(request, name, root)
    except user_overlay.ConfigResolveError:
        return None


def _merge_chat_language_models(link: Path, source: Path) -> None:
    """Refresh the repo entries of ``link`` by name, keeping machine-added ones."""
    if link.is_symlink():
        unprotect_symlink(_LABEL, link)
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

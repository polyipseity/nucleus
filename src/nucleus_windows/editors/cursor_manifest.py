"""Converging managed Cursor extension parity.

The ``cursor`` CLI receives the same managed extension list VS Code receives, so
both editors carry one payload, and the extension directory below the user
profile is then pruned: a folder Cursor wrote for an extension outside the list,
or for a version the lockfile no longer pins, is deleted so the next launch
re-resolves it. Version pins come from ``lockfile.json``'s ``suggestions.cursor``.

A CLI missing from ``PATH`` is reported and skipped, because bootstrap may run
before the first app launch settles ``PATH``. An extension the CLI refuses to
install or remove is reported and the sync carries on: the two editors are meant
to carry the same set, so aborting would cost every later extension its parity.
"""

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("sync_cursor_extension_manifest",)

"""The command label every line of this module carries."""
_COMMAND = "cursor-extensions"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The Cursor CLI command, resolved from ``PATH``."""
_CLI = "cursor"

"""The managed extension list, the same baseline VS Code receives."""
_MANAGED = (
    "asvetliakov.vscode-neovim",
    "arrterian.nix-env-selector",
    "astral-sh.ty",
    "charliermarsh.ruff",
    "christian-kohler.npm-intellisense",
    "christian-kohler.path-intellisense",
    "cl.eide",
    "cschlosser.doxdocgen",
    "davidanson.vscode-markdownlint",
    "dbaeumer.vscode-eslint",
    "docker.docker",
    "editorconfig.editorconfig",
    "esbenp.prettier-vscode",
    "github.codespaces",
    "github.remotehub",
    "github.vscode-github-actions",
    "heaths.vscode-guid",
    "ibm.output-colorizer",
    "icrawl.discord-vscode",
    "james-yu.latex-workshop",
    "jnoortheen.nix-ide",
    "keroc.hex-fmt",
    "mark-hansen.hledger-vscode",
    "mkhl.direnv",
    "ms-azuretools.vscode-containers",
    "ms-ceintl.vscode-language-pack-zh-hant",
    "ms-python.debugpy",
    "ms-python.python",
    "ms-python.vscode-python-envs",
    "ms-toolsai.datawrangler",
    "ms-toolsai.jupyter",
    "ms-toolsai.jupyter-keymap",
    "ms-toolsai.jupyter-renderers",
    "ms-toolsai.vscode-jupyter-cell-tags",
    "ms-toolsai.vscode-jupyter-slideshow",
    "ms-vscode-remote.remote-containers",
    "ms-vscode-remote.remote-ssh",
    "ms-vscode-remote.remote-ssh-edit",
    "ms-vscode-remote.remote-wsl",
    "ms-vscode.cmake-tools",
    "ms-vscode.cpp-devtools",
    "ms-vscode.cpptools",
    "ms-vscode.cpptools-extension-pack",
    "ms-vscode.cpptools-themes",
    "ms-vscode.hexeditor",
    "ms-vscode.makefile-tools",
    "ms-vscode.powershell",
    "ms-vscode.remote-explorer",
    "ms-vscode.remote-repositories",
    "ms-vscode.remote-server",
    "ms-vscode.vscode-chat-customizations-evaluations",
    "ms-vscode.vscode-serial-monitor",
    "ms-vsliveshare.vsliveshare",
    "myriad-dreamin.tinymist",
    "redhat.vscode-yaml",
    "rust-lang.rust-analyzer",
    "s-nlf-fh.glassit",
    "sjhuangx.vscode-scheme",
    "sst-dev.opencode-v2",
    "streetsidesoftware.code-spell-checker",
    "svelte.svelte-vscode",
    "takumii.markdowntable",
    "tamasfe.even-better-toml",
    "tweag.vscode-nickel",
    "vadimcn.vscode-lldb",
)

"""The one managed extension installed on its stable channel only.

WHY: its pre-release builds crash the editor, and every other extension is asked
for ``--pre-release`` because the CLI falls back to stable when a pre-release
channel does not exist.
"""
_STABLE_ONLY = "myriad-dreamin.tinymist"

"""The extension directory Cursor owns, relative to the user profile."""
_EXTENSIONS_DIR = Path(".cursor") / "extensions"

"""The derived manifest Cursor writes on startup, inside the extension directory."""
_DERIVED_MANIFEST = "extensions.json"

"""Cursor's deferred-deletion marker, inside the extension directory."""
_OBSOLETE_MARKER = ".obsolete"


def sync_cursor_extension_manifest(
    *,
    repo_root: Path,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Install the managed extensions on Cursor, or remove them.

    ``repo_root`` locates ``src/lockfiles/lockfile.json``; an absent lockfile, or
    one without ``suggestions.cursor``, leaves every extension unpinned.
    """
    _converge(_version_pins(repo_root), enabled=enabled, report=report, stage=stage)


def _converge(
    pins: Mapping[str, str],
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge Cursor's extension set and extension directory on this host.

    WHY the guard: everything this function does is Windows state -- the
    ``cursor`` CLI on ``PATH`` and the extension directory below the user
    profile -- so a run on any other host has nothing to converge and must not
    invent directories, spawn a CLI, or delete folders there.
    """
    if sys.platform != "win32":
        return
    cli = shutil.which(_CLI)
    if cli is None or not cli.strip():
        _emit("Skipping Cursor extension sync: 'cursor' not found in PATH.", None)
        return
    for extension_id in _MANAGED:
        if enabled:
            _install(
                cli, extension_id, pins.get(extension_id), report=report, stage=stage
            )
        else:
            _uninstall(cli, extension_id, report=report, stage=stage)
    if not enabled:
        return
    extensions_dir = _home() / _EXTENSIONS_DIR
    if not extensions_dir.is_dir():
        return
    _prune(extensions_dir, pins)
    _discard(extensions_dir / _DERIVED_MANIFEST)
    _discard(extensions_dir / _OBSOLETE_MARKER)


def _install(
    cli: str,
    extension_id: str,
    version: str | None,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Install one managed extension, reporting a refusal without aborting."""
    spec = extension_id if version is None else f"{extension_id}@{version}"
    argv = [cli, "--install-extension", spec]
    if extension_id != _STABLE_ONLY:
        argv.append("--pre-release")
    argv.append("--force")
    _report_refusal(
        stream.run(
            argv,
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        ),
        f"Cursor extension install failed: {extension_id}",
    )


def _uninstall(
    cli: str,
    extension_id: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Remove one managed extension, reporting a refusal without aborting."""
    _report_refusal(
        stream.run(
            [cli, "--uninstall-extension", extension_id],
            display=stream.Display.LIVE,
            label=_COMMAND,
            check=False,
            report=report,
            stage=stage,
        ),
        f"Cursor extension uninstall failed: {extension_id}",
    )


def _report_refusal(completed: process.Completed, label: str) -> None:
    """Warn about ``label`` with the exit status and both streams, unless it succeeded."""
    if completed.ok:
        return
    _emit(
        f"{label} (exit {completed.returncode}) — {_reported_output(completed)}",
        Level.WARNING,
    )


def _reported_output(completed: process.Completed) -> str:
    """Return both captured streams as one line.

    WHY: the merged stream text is split on whitespace and joined with single
    spaces, so a multi-line CLI failure stays on one report line.
    """
    return " ".join(f"{completed.stdout}{completed.stderr}".split())


def _prune(extensions_dir: Path, pins: Mapping[str, str]) -> None:
    """Delete every extension folder that is unmanaged or off its pinned version.

    Folders are named ``publisher.name-version``, so the managed identity is a
    prefix match and the version is whatever follows the last dash.
    """
    for folder in sorted(extensions_dir.iterdir()):
        if not folder.is_dir():
            continue
        folder_name = folder.name
        matched_id = _managed_id(folder_name)
        if matched_id is None:
            shutil.rmtree(folder)
            _emit(f"pruned non-managed folder: {folder_name}", None)
            continue
        pinned = pins.get(matched_id)
        if pinned is None or _same(folder_name, matched_id):
            continue
        last_dash = folder_name.rfind("-")
        if last_dash <= 0:
            continue
        if _same(folder_name[last_dash + 1 :], pinned):
            continue
        shutil.rmtree(folder)
        _emit(f"pruned stale version folder: {folder_name}", None)


def _managed_id(folder_name: str) -> str | None:
    """Return the managed id ``folder_name`` belongs to, or ``None`` when unmanaged.

    The comparison is case-insensitive.
    """
    for extension_id in _MANAGED:
        if _same(folder_name, extension_id):
            return extension_id
        if folder_name.casefold().startswith(f"{extension_id}-".casefold()):
            return extension_id
    return None


def _same(left: str, right: str) -> bool:
    """Return whether ``left`` and ``right`` differ only in case."""
    return left.casefold() == right.casefold()


def _discard(path: Path) -> None:
    """Delete ``path`` when it exists, never failing the sync.

    WHY: Cursor writes both files on startup, so neither exists before the first
    launch, and a stale one only hides a newly added extension until the next
    rescan; a failed delete is ignored.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return


def _version_pins(repo_root: Path) -> dict[str, str]:
    """Return the ``suggestions.cursor`` version pins of the repository lockfile."""
    lockfile = repo_root / _LOCKFILE
    if not lockfile.exists():
        return {}
    document = jsonio.read(lockfile)
    if not isinstance(document, Mapping):
        return {}
    suggestions = cast("Mapping[str, JSON]", document).get("suggestions")
    if not isinstance(suggestions, Mapping):
        return {}
    cursor = cast("Mapping[str, JSON]", suggestions).get("cursor")
    if not isinstance(cursor, Mapping):
        return {}
    return {
        key: value
        for key, value in cast("Mapping[str, JSON]", cursor).items()
        if isinstance(value, str) and value
    }


def _home() -> Path:
    """Return the invoking user's profile directory.

    WHY: read ``HOME`` first; ``Path.home()`` ignores it on Windows, where
    ``ntpath`` resolves ``~`` from ``USERPROFILE``; a process that leaves
    ``HOME`` unset reaches the same profile there.
    """
    home = os.environ.get("HOME")
    return Path(home) if bool(home) else Path.home()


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

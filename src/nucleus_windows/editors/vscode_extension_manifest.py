"""Converging the managed VS Code extension baseline on both VS Code channels.

``code`` and ``code-insiders`` each receive the same managed extension list, and
each channel's extension directory is then pruned: a folder VS Code wrote for an
extension outside the list, or for a version the lockfile no longer pins, is
deleted so the next launch re-resolves it. Version pins come from
``lockfile.json``'s ``suggestions.vscode``.

A channel whose CLI is not in ``PATH`` is reported and skipped, because bootstrap
may run before the first app launch settles ``PATH``. An extension the CLI
refuses to install or remove aborts the sync: both channels are meant to carry
the same set, so carrying on would leave one converged and the other not.
"""

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("ExtensionManifestError", "sync_vscode_extension_manifest")

"""The command label every line of this module carries."""
_COMMAND = "vscode-extensions"

"""The consolidated lockfile, relative to the repository root."""
_LOCKFILE = Path("src") / "lockfiles" / "lockfile.json"

"""The managed extension list, in install order."""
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

WHY: its pre-release builds have caused editor crashes, and every other extension
is asked for ``--pre-release`` because VS Code falls back to stable when a
pre-release channel does not exist.
"""
_STABLE_ONLY = "myriad-dreamin.tinymist"

"""The derived manifest VS Code writes on startup, inside every extension directory."""
_DERIVED_MANIFEST = "extensions.json"

"""VS Code's deferred-deletion marker, inside every extension directory."""
_OBSOLETE_MARKER = ".obsolete"


class ExtensionManifestError(Exception):
    """An extension the VS Code CLI refused to install or remove."""


@dataclass(frozen=True, slots=True)
class _Channel:
    """One VS Code channel: its name, its CLI command, and its extension directory."""

    name: str
    command: str
    extensions: Path


"""The channels the managed list converges, with the directory each one owns."""
_CHANNELS = (
    _Channel("stable", "code", Path(".vscode") / "extensions"),
    _Channel("insiders", "code-insiders", Path(".vscode-insiders") / "extensions"),
)


def sync_vscode_extension_manifest(
    *,
    repo_root: Path,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Install the managed extensions on both channels, or remove them.

    ``repo_root`` locates ``src/lockfiles/lockfile.json``; an absent lockfile, or
    one without ``suggestions.vscode``, leaves every extension unpinned.
    """
    pins = _version_pins(repo_root)
    home = _home()
    for channel in _CHANNELS:
        _sync_channel(
            channel,
            home / channel.extensions,
            pins,
            enabled=enabled,
            report=report,
            stage=stage,
        )


def _sync_channel(
    channel: _Channel,
    extensions_dir: Path,
    pins: Mapping[str, str],
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge ``channel``'s extensions, then prune its extension directory."""
    # WHY: what this converges is Windows state -- the VS Code CLIs below the
    # user profile and the extension directories they write -- so a run on any
    # other host has nothing to converge and must not invent directories there.
    if sys.platform != "win32":
        return
    cli = shutil.which(channel.command)
    if cli is None or not cli.strip():
        _emit(
            f"Skipping VS Code {channel.name} extension sync: "
            f"'{channel.command}' not found in PATH.",
            None,
        )
        return
    for extension_id in _MANAGED:
        if enabled:
            _install(
                cli, extension_id, pins.get(extension_id), report=report, stage=stage
            )
        else:
            _uninstall(cli, extension_id, report=report, stage=stage)
    if not enabled or not extensions_dir.is_dir():
        return
    _prune(extensions_dir, channel.name, pins)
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
    """Install one managed extension, raising when the CLI exits non-zero."""
    spec = extension_id if version is None else f"{extension_id}@{version}"
    argv = [cli, "--install-extension", spec]
    if extension_id != _STABLE_ONLY:
        argv.append("--pre-release")
    argv.append("--force")
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if completed.ok:
        return
    message = (
        f"VS Code extension install failed: {extension_id} "
        f"(exit {completed.returncode}) — {_reported_output(completed)}"
    )
    _emit(message, Level.ERROR)
    raise ExtensionManifestError(message)


def _uninstall(
    cli: str,
    extension_id: str,
    *,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Remove one managed extension, raising when the CLI exits non-zero."""
    completed = stream.run(
        [cli, "--uninstall-extension", extension_id],
        display=stream.Display.LIVE,
        label=_COMMAND,
        check=False,
        report=report,
        stage=stage,
    )
    if completed.ok:
        return
    message = (
        f"VS Code extension uninstall failed: {extension_id} "
        f"(exit {completed.returncode}) — {_reported_output(completed)}"
    )
    _emit(message, Level.ERROR)
    raise ExtensionManifestError(message)


def _reported_output(completed: process.Completed) -> str:
    """Return both captured streams as one line.

    WHY: the merged stream text is split on whitespace and joined with single
    spaces, so a multi-line CLI failure stays on one report line.
    """
    return " ".join(f"{completed.stdout}{completed.stderr}".split())


def _prune(extensions_dir: Path, channel_name: str, pins: Mapping[str, str]) -> None:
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
            _remove_folder(folder)
            _emit(
                f"pruned non-managed folder: {folder_name} ({channel_name})",
                None,
            )
            continue
        pinned = pins.get(matched_id)
        if pinned is None or _same(folder_name, matched_id):
            continue
        last_dash = folder_name.rfind("-")
        if last_dash <= 0:
            continue
        if _same(folder_name[last_dash + 1 :], pinned):
            continue
        _remove_folder(folder)
        _emit(
            f"pruned stale version folder: {folder_name} ({channel_name})",
            None,
        )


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


def _remove_folder(folder: Path) -> None:
    """Delete ``folder`` and everything inside it."""
    shutil.rmtree(folder)


def _discard(path: Path) -> None:
    """Delete ``path`` when it exists, never failing the sync.

    WHY: VS Code writes both files on startup, so neither exists before the first
    launch, and a stale one only costs a re-resolve; a failed delete is ignored.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return


def _version_pins(repo_root: Path) -> dict[str, str]:
    """Return the ``suggestions.vscode`` version pins of the repository lockfile."""
    lockfile = repo_root / _LOCKFILE
    if not lockfile.exists():
        return {}
    document = jsonio.read(lockfile)
    if not isinstance(document, Mapping):
        return {}
    suggestions = cast("Mapping[str, JSON]", document).get("suggestions")
    if not isinstance(suggestions, Mapping):
        return {}
    vscode = cast("Mapping[str, JSON]", suggestions).get("vscode")
    if not isinstance(vscode, Mapping):
        return {}
    return {
        key: value
        for key, value in cast("Mapping[str, JSON]", vscode).items()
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

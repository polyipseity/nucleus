"""The managed block in the PowerShell profile, and the PSSA settings link.

This module owns a bounded region of the two PowerShell profiles by exact
sentinel text, and deploys ``PSScriptAnalyzerSettings.psd1`` beside the
current-host profile as a writable symlink. The block's content is the shared
cross-platform profile with the Windows tokens substituted and the POSIX-only
tokens cleared, so the parity content keeps one source.

The sentinels are compared by exact text on purpose: an older wording is not
stripped, because a block this version does not recognise belongs to the user.
"""

import os
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import fs, identity, output
from nucleus.core.output import Level
from nucleus_windows import config_deploy

"""Public API of this module."""
__all__ = ("block", "converge", "profile_paths")

"""The command the profile lines carry."""
_LABEL = "shell-profile"

"""The command the settings-link lines carry."""
_PSSA_LABEL = "pwsh-pssa"

"""The opening sentinel, compared by exact text."""
_START = "# >>> begin nucleus-managed: shell profile >>>"

"""The closing sentinel, compared by exact text."""
_END = "# <<< end nucleus-managed: shell profile <<<"

"""The token the PATH prepend snippet replaces."""
_PREPEND = "__NUCLEUS_PREPEND_PATH__"

"""The token the PATH append snippet replaces."""
_APPEND = "__NUCLEUS_APPEND_PATH__"

"""The token the LLVM bin directory replaces."""
_LLVM = "__NUCLEUS_LLVM_BIN_DIR__"

"""The token the shell integration display name replaces."""
_SHELL_NAME_TOKEN = "__NUCLEUS_SHELL_LABEL__"

"""The POSIX-only tokens cleared into a Windows profile."""
_POSIX_TOKENS = (
    "__MANAGED_PREPEND_PATH__",
    "__MANAGED_APPEND_PATH__",
    "__ENV_CC__",
    "__ENV_CXX__",
    "__ENV_LD__",
    "__ENV_SSH_AUTH_SOCK__",
    "__DEFAULT_DEV_TOOLS_PATH__",
    "__SSH_AGENT_TTY_BIN__",
    "__GPG_CONNECT_AGENT_BIN__",
    "__AGENT_ENV_VAR_NAMES__",
    "__AGENT_DEVIN_POSIX_PATH__",
)

"""The shared profile holding the managed block, repo-relative."""
_SHARED_PROFILE = Path("src", "nucleus_utils", "shell", "profile.ps1.in")

"""The analyser settings file deployed beside the current-host profile."""
_SETTINGS = "PSScriptAnalyzerSettings.psd1"


def profile_paths(home: Path) -> tuple[Path, ...]:
    """Return the two profiles the block belongs in, deduplicated.

    ``$PROFILE.CurrentUserCurrentHost`` is the host-specific file and
    ``$PROFILE.CurrentUserAllHosts`` is ``profile.ps1`` in the same directory.
    PowerShell 7 puts both below ``Documents\\PowerShell``.
    """
    directory = home / "Documents" / "PowerShell"
    return (directory / "Microsoft.PowerShell_profile.ps1", directory / "profile.ps1")


def block(
    shared: str, prepend: Sequence[str], append: Sequence[str], llvm_bin: str
) -> tuple[str, ...]:
    """Return the managed block's lines, from the shared profile.

    The Windows PATH and LLVM tokens are substituted and the POSIX-only tokens
    are cleared to empty strings. Each PATH entry becomes a variable
    definition, a guard, and a PATH assignment.
    """
    text = shared
    for token, lines in (
        (_PREPEND, _path_lines(prepend, before=True)),
        (_APPEND, _path_lines(append, before=False)),
        (_LLVM, llvm_bin),
        (_SHELL_NAME_TOKEN, identity.SHELL.name),
    ):
        replacement = lines if isinstance(lines, str) else "\r\n".join(lines)
        text = text.replace(token, replacement)
    for token in _POSIX_TOKENS:
        text = text.replace(token, "")
    body = text.splitlines()
    return (_START, *body, _END)


def _path_lines(components: Iterable[str], *, before: bool) -> tuple[str, ...]:
    """Return the per-component PATH snippet for one side of the default PATH."""
    lines: list[str] = []
    for component in components:
        name = component.removesuffix("\\bin").lstrip(".")
        variable = f"{name}BinDir"
        lines.append(f'${variable} = Join-Path $env:USERPROFILE "{component}"')
        lines.append(f'if ($env:PATH -notlike "*${variable}*") {{')
        lines.append(
            f'  $env:PATH = "${variable};$env:PATH"'
            if before
            else f'  $env:PATH = "$env:PATH;${variable}"'
        )
        lines.append("}")
    return tuple(lines)


def converge(
    repo_root: Path,
    user: str,
    *,
    enabled: bool,
    profiles: Sequence[Path] | None = None,
    prepend: Sequence[str] = (),
    append: Sequence[str] = (),
    llvm_bin: str = "",
    effects: _Effects | None = None,
) -> None:
    """Write or remove the managed block, then converge the settings link.

    Raises:
        ShellProfileError: When the settings link cannot be deployed while
            enabled, because a missing analyser config would make the profile
            lint differently from how this repo defines it.
    """
    applied = _default_effects() if effects is None else effects
    shared = applied.read(repo_root / _SHARED_PROFILE)
    managed = block(shared, prepend, append, llvm_bin)
    for path in _paths(profiles):
        _converge_profile(path, managed, enabled=enabled, effects=applied)
    current = _current_host(profiles)
    if not enabled:
        settings = current.parent / _SETTINGS
        if settings.is_file():
            applied.remove(settings)
            _report(Level.NOTICE, f"removed {settings}")
        return
    resolved_root = repo_root
    applied.deploy_link(
        _PSSA_LABEL,
        user,
        "pwsh",
        _SETTINGS,
        resolved_root,
        current.parent / _SETTINGS,
    )


def _converge_profile(
    path: Path, managed: Sequence[str], *, enabled: bool, effects: _Effects
) -> None:
    """Replace the managed block in one profile, or strip it when disabled."""
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
    existing = effects.read(path).splitlines() if effects.exists(path) else []
    kept: list[str] = []
    inside = False
    for line in existing:
        if line == _START:
            inside = True
            continue
        if line == _END:
            inside = False
            continue
        if not inside:
            kept.append(line)
    if enabled:
        if kept and kept[-1].strip():
            kept.append("")
        kept.extend(managed)
    if any(line.strip() for line in kept):
        effects.write(path, kept)
    elif effects.exists(path):
        effects.remove(path)


@dataclass(frozen=True, slots=True)
class _Effects:
    """Every side effect the convergence needs, named once."""

    deploy_link: Callable[[str, str, str, str, Path, Path], None]
    """Deploy the writable symlink the method-1 policy prescribes."""

    exists: Callable[[Path], bool]
    """Answer whether a path exists."""

    read: Callable[[Path], str]
    """Return a file's text."""

    remove: Callable[[Path], None]
    """Remove a file."""

    write: Callable[[Path, Sequence[str]], None]
    """Write lines to a file, one per line."""


class ShellProfileError(RuntimeError):
    """The profile block or the settings link could not be converged."""


def _default_effects() -> _Effects:
    """Return the effects bound to the real filesystem."""
    return _Effects(
        deploy_link=_deploy_link,
        exists=lambda path: path.exists() or path.is_symlink(),
        read=fs.read_text,
        remove=_remove,
        write=_write,
    )


def _deploy_link(
    label: str,
    user: str,
    config_name: str,
    relative: str,
    repo_root: Path,
    target: Path,
) -> None:
    """Deploy one writable symlink through the shared engine."""
    try:
        result = config_deploy.deploy_user_writable_symlink(
            label, user, config_name, relative, repo_root, target
        )
    except config_deploy.ConfigDeployError as error:
        raise ShellProfileError(str(error)) from error
    _report(Level.NOTICE, result.message)


def _remove(path: Path) -> None:
    """Remove ``path``, which every removal here only does when it is a file."""
    path.unlink()


def _write(path: Path, lines: Sequence[str]) -> None:
    """Write ``lines`` to ``path`` with a trailing newline."""
    fs.write_text(path, "\n".join(lines) + "\n")


def _paths(profiles: Sequence[Path] | None) -> tuple[Path, ...]:
    """Return the profiles to converge, or the two the host actually uses."""
    if profiles is not None:
        return tuple(dict.fromkeys(profiles))
    return profile_paths(_home())


def _current_host(profiles: Sequence[Path] | None) -> Path:
    """Return the current-host profile, which carries the settings link."""
    return _paths(profiles)[0]


def _home() -> Path:
    """Return the profile directory the two PowerShell profiles hang below."""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME")
    if not bool(home):
        raise ShellProfileError(
            "neither USERPROFILE nor HOME names the profile directory"
        )
    return Path(home)


def _report(level: Level | None, message: str) -> None:
    """Write one console line for ``message``."""
    output.emit(
        _LABEL,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

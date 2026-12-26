"""Linking VS Code's per-channel config files and directories to the overlay.

Both channels, ``Code`` and ``Code - Insiders``, own a ``User`` data directory
below ``%APPDATA%``; every managed item there is replaced with a symlink into
``src/users/<user>/vscode/``, so each VS Code write appears immediately as an
unstaged git diff. ``keybindings`` and the ``chatLanguageModels`` source are
host-keyed to ``Windows``, so the repo tree stays shared across hosts.

``chatLanguageModels.json`` is the one exception: it is a regular file whose
model entries are merged by name from the repo source, so model entries VS Code
adds survive the next sync. Every other item has three conflict outcomes: a
correct symlink is a no-op, a symlink elsewhere is replaced, and a real file or
directory aborts the run, because merging it by hand is the only way to keep its
content.

The merge is written through :mod:`nucleus.core.jsonio`, which adds a trailing
newline. Symlink creation needs Developer Mode or an elevated session, which
the run checks once up front.
"""

import ctypes
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import jsonio, output, process, stream
from nucleus.core.jsonio import JSON
from nucleus.core.output import Level

"""Public API of this module."""
__all__ = ("VSCodeConfigError", "sync_vscode_config")

"""The command label every line of this module carries."""
_COMMAND = "vscode-config"

"""The overlay config directory below ``src/users/<user>/``."""
_CONFIG = "vscode"

"""The host whose keybindings and model sources this module links."""
_HOST = "Windows"

"""The VS Code channels whose ``User`` directory is converged."""
_CHANNELS = ("Code", "Code - Insiders")

"""The managed files as repo source name and channel-side file name, in link order."""
_MANAGED_FILES = (
    (f"keybindings.{_HOST}.json", "keybindings.json"),
    ("mcp.json", "mcp.json"),
    ("settings.json", "settings.json"),
    ("tasks.json", "tasks.json"),
)

"""The managed directories as repo alias and channel-side path, in link order.

WHY the alias: Copilot Chat nests its memories under a long per-extension
subpath that is awkward in a git tree.
"""
_MANAGED_DIRS = (
    (
        "copilot-memories",
        Path("globalStorage") / "github.copilot-chat" / "memory-tool" / "memories",
    ),
    ("profiles", Path("profiles")),
    ("prompts", Path("prompts")),
    ("snippets", Path("snippets")),
)

"""The repo source of the model entries merged into each channel."""
_CHAT_LANGUAGE_MODELS = f"chatLanguageModels.{_HOST}.json"

"""The registry key holding whether Developer Mode allows unprivileged symlinks."""
_APP_MODEL_UNLOCK = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"

"""The registry value inside :data:`_APP_MODEL_UNLOCK` that grants the privilege."""
_DEVELOPER_MODE_VALUE = "AllowDevelopmentWithoutDevLicense"


class VSCodeConfigError(Exception):
    """A VS Code config run that cannot link, merge, or protect an item."""


def sync_vscode_config(
    *,
    repo_root: Path,
    enabled: bool,
    username: str | None = None,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Link every managed VS Code config item, or remove the links.

    ``repo_root`` locates ``src/users/<username>/vscode/``; ``username`` selects
    which overlay supplies the managed items and defaults to the invoking user.

    A real file or directory where a managed symlink belongs is reported and
    stops the run, because its content has to be merged by hand first. Removal
    leaves a symlink pointing outside the repo alone, and reports the merge-managed
    ``chatLanguageModels.json`` as previously managed.
    """
    if enabled:
        _require_symlink_privilege(report=report, stage=stage)
    user = _username() if username is None else username
    for user_dir in _user_dirs():
        for repo_file, link_name in _MANAGED_FILES:
            source = _resolve_file(repo_root, user, repo_file)
            if not _sync_link(
                source,
                user_dir / link_name,
                noun="file",
                enabled=enabled,
                report=report,
                stage=stage,
            ):
                return
        for alias, relative in _MANAGED_DIRS:
            source = _resolve_entry(repo_root, user, alias)
            if not _sync_link(
                source,
                user_dir / relative,
                noun="dir",
                enabled=enabled,
                report=report,
                stage=stage,
            ):
                return
        _sync_chat_language_models(
            repo_root, user, user_dir, enabled=enabled, report=report, stage=stage
        )


def _sync_link(
    source: Path,
    link: Path,
    *,
    noun: str,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> bool:
    """Converge one managed item and return whether the run may continue."""
    if not enabled:
        # A symlink pointing elsewhere was not created by us, so it is kept.
        if link.is_symlink() and _same_target(link, source):
            _set_delete_protection(link, remove=True, report=report, stage=stage)
            link.unlink()
            _emit(f"removed VS Code config {noun} symlink: {link}", None)
        return True
    if link.is_symlink():
        if _same_target(link, source):
            return True
        _set_delete_protection(link, remove=True, report=report, stage=stage)
        link.unlink()
    elif link.exists():
        _emit(
            f"Sync-VSCodeConfig: {link} is not a managed symlink — merge any "
            f"wanted content into {source} and remove it, then re-run apply.",
            Level.ERROR,
        )
        return False
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(source)
    _set_delete_protection(link, remove=False, report=report, stage=stage)
    _emit(f"linked VS Code config {noun}: {link} -> {source}", None)
    return True


def _sync_chat_language_models(
    repo_root: Path,
    user: str,
    user_dir: Path,
    *,
    enabled: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Converge the merge-managed ``chatLanguageModels.json`` of one channel."""
    destination = user_dir / "chatLanguageModels.json"
    if not enabled:
        if destination.exists():
            _emit(
                f"chatLanguageModels.json at {destination} was previously managed. "
                "Delete manually if no longer needed.",
                Level.WARNING,
            )
        return
    # Remove any old symlink first, so the merge writes a regular file.
    if destination.is_symlink():
        _set_delete_protection(destination, remove=True, report=report, stage=stage)
        destination.unlink()
    _merge_chat_language_models(
        _resolve_file(repo_root, user, _CHAT_LANGUAGE_MODELS), destination
    )


def _merge_chat_language_models(source: Path, destination: Path) -> None:
    """Merge ``source``'s model entries into ``destination`` by name and report it.

    A repo entry replaces the destination entry with the same name and is
    appended when the destination has none, so VS Code-added entries survive.
    """
    repo_items = _array(jsonio.read(source))
    existing = _destination_items(destination)
    merged = _merged(existing, repo_items)
    # WHY the early return: a converged destination must stay untouched, or every
    # apply rewrites the file and reports a merge that changed nothing.
    if destination.is_file() and merged == existing:
        return
    jsonio.write_atomic(destination, merged)
    _emit(f"merged chatLanguageModels from {source} to {destination}", None)


def _destination_items(destination: Path) -> list[JSON]:
    """Return the model entries ``destination`` already holds, empty when it holds none."""
    if not destination.is_file():
        return []
    raw = destination.read_text(encoding="utf-8")
    if not raw.strip():
        return []
    return _array(jsonio.loads(raw, source=str(destination)))


def _merged(existing: Sequence[JSON], repo_items: Sequence[JSON]) -> list[JSON]:
    """Return ``existing`` with every ``repo_items`` entry merged in by name."""
    merged = list(existing)
    for item in repo_items:
        index = _named(merged, item)
        if index is None:
            merged.append(item)
        else:
            merged[index] = item
    return merged


def _named(entries: Sequence[JSON], item: JSON) -> int | None:
    """Return the index of the first entry named as ``item`` is, case-insensitively."""
    name = _name(item)
    if name is None:
        return None
    for index, entry in enumerate(entries):
        if _name(entry) == name:
            return index
    return None


def _name(entry: JSON) -> str | None:
    """Return the case-folded ``name`` of the object ``entry``, if it carries one.

    WHY the fold: ``name`` matching is case-insensitive.
    """
    if not isinstance(entry, Mapping):
        return None
    name = cast("Mapping[str, JSON]", entry).get("name")
    return name.casefold() if isinstance(name, str) else None


def _array(value: JSON) -> list[JSON]:
    """Return ``value`` as a list of entries, empty when it is not an array."""
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _user_dirs() -> tuple[Path, ...]:
    """Return the ``User`` data directory of every VS Code channel.

    WHY ``%APPDATA%``: the invoking profile plus ``AppData\\Roaming`` names the
    same directory; reading the variable it stands for means a host without an
    application-data directory converges nothing instead of inventing a path
    below a profile.
    """
    app_data = os.environ.get("APPDATA")
    if not bool(app_data):
        return ()
    return tuple(Path(app_data) / channel / "User" for channel in _CHANNELS)


def _same_target(link: Path, source: Path) -> bool:
    r"""Return whether ``link`` reaches ``source``.

    WHY the resolve: the deny-delete ACE this module leaves on a Windows link sits
    on the link, so a converged link is recognised from the path the filesystem
    ends at rather than from the target text read off the link. The two sibling
    convergers, ``symlinks._place_link`` and ``nucleus_windows.managed_links``,
    resolve for the same reason, which also folds the ``\\?\`` form and the case
    differences the filesystem itself ignores.
    """
    if not link.is_symlink():
        return False
    return link.resolve() == source.resolve()


def _resolve_entry(repo_root: Path, user: str, entry_name: str) -> Path:
    """Return the per-user, else default, overlay entry named ``entry_name``."""
    per_user = repo_root / "src" / "users" / user / _CONFIG / entry_name
    default = repo_root / "src" / "users" / "default" / _CONFIG / entry_name
    for candidate in (per_user, default):
        if candidate.exists():
            return candidate
    raise VSCodeConfigError(
        f"Resolve-UserConfigFirstLevelEntry: no source found for user '{user}', "
        f"config '{_CONFIG}', entry '{entry_name}' "
        f"(tried '{per_user}' and '{default}')"
    )


def _resolve_file(repo_root: Path, user: str, relative: str) -> Path:
    """Return the overlay file ``relative`` names, per-user entry first then default.

    Only the first path segment is overlay-merged; the rest resolves inside the
    entry that segment selected.
    """
    segment, _, rest = relative.partition("/")
    per_user = repo_root / "src" / "users" / user / _CONFIG / segment
    default = repo_root / "src" / "users" / "default" / _CONFIG / segment
    if per_user.exists():
        entry = per_user
    elif default.exists():
        entry = default
    else:
        raise VSCodeConfigError(
            f"Resolve-UserConfigFile: no first-level entry for user '{user}', "
            f"config '{_CONFIG}', relative path '{relative}' "
            f"(tried '{per_user}' and '{default}')"
        )
    resolved = entry / rest if rest else entry
    if resolved.exists():
        return resolved
    raise VSCodeConfigError(
        f"Resolve-UserConfigFile: no source found for user '{user}', config "
        f"'{_CONFIG}', relative path '{relative}' (resolved '{resolved}')"
    )


def _require_symlink_privilege(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> None:
    """Refuse to create symlinks without Developer Mode or an elevated session."""
    if sys.platform != "win32":
        return
    if _elevated() or _developer_mode(report=report, stage=stage):
        return
    raise VSCodeConfigError(
        "Sync-VSCodeConfig requires Developer Mode or an elevated session to create "
        "symlinks.  Enable Developer Mode in Settings -> System -> For Developers."
    )


def _elevated() -> bool:
    """Return whether the invoking Windows token is elevated."""
    windll = ctypes.windll  # ty: ignore[possibly-missing-attribute] - Windows-only ctypes attribute
    return bool(windll.shell32.IsUserAnAdmin())


def _developer_mode(
    *, report: stream.Report | None = None, stage: str = "rebuild"
) -> bool:
    """Return whether Windows Developer Mode grants unprivileged symlink creation."""
    completed = stream.run(
        (
            process.executable("reg"),
            "query",
            _APP_MODEL_UNLOCK,
            "/v",
            _DEVELOPER_MODE_VALUE,
        ),
        display=stream.Display.LIVE,
        label=_COMMAND,
        out=sys.stderr,
        err=sys.stderr,
        check=False,
        report=report,
        stage=stage,
    )
    return completed.ok and "0x1" in completed.stdout


def _set_delete_protection(
    path: Path,
    *,
    remove: bool,
    report: stream.Report | None = None,
    stage: str = "rebuild",
) -> None:
    """Deny the invoking user the delete permission on the symlink ``path``, or clear it.

    WHY: ``icacls`` with ``/L`` and a deny ACE is an operation on a link's own
    security descriptor. Only Windows has that security model, so a run on
    another host performs nothing here rather than inventing a privilege it does
    not have.
    """
    if sys.platform != "win32":
        return
    principal = _principal()
    if remove:
        argv = (
            process.executable("icacls"),
            str(path),
            "/L",
            "/remove:d",
            principal,
        )
        failure = f"could not clear delete-protection ACL from {path} before update"
    else:
        argv = (
            process.executable("icacls"),
            str(path),
            "/L",
            "/deny",
            f"{principal}:(D)",
        )
        failure = f"could not apply delete-protection ACL to {path}"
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
    # WHY both streams: combine stdout and stderr so the failure names all `icacls` output.
    message = f"{failure} : {completed.stdout}{completed.stderr}"
    _emit(message, Level.ERROR)
    raise VSCodeConfigError(message)


def _principal() -> str:
    """Return the invoking user as ``icacls`` names it, ``DOMAIN\\user``."""
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def _username() -> str:
    """Return the invoking user from ``USERNAME``."""
    return os.environ.get("USERNAME", "")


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

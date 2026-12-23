"""Deploying managed configs on Windows, in config-policy priority order.

The three methods differ in how the target carries the source: a writable
symlink (method 1, the default), a read-only copy (method 2, the fallback), or a
merge into the app-owned file. Every deployment returns :class:`Deployment`
carrying ``changed`` and ``message``, so callers log uniformly. The applied
DSC file set is also assembled here from the host's files and each selected
user's registry record.

Symlinks need Developer Mode, enabled through
``Microsoft.Windows.Settings/DeveloperMode`` in
``src/nucleus_windows/host/system/developer-mode.dsc.yml``.
"""

import json
import re
import shutil
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import fs
from nucleus.core.user_overlay import resolve_user_config_file
from nucleus_windows.user_registry import UserRecord

"""Public API of this module."""
__all__ = (
    "ConfigDeployError",
    "Deployment",
    "config_files",
    "deploy_merge",
    "deploy_read_only",
    "deploy_user_writable_symlink",
    "deploy_writable_symlink",
)

"""The mode a read-only deployment carries."""
_READ_ONLY = 0o444

"""Any other INI section header, which ends the merged section."""
_SECTION_HEADER = re.compile(r"^\[.*\]$")


class ConfigDeployError(Exception):
    """A deployment whose source is missing or whose merge cannot be written."""


@dataclass(frozen=True, slots=True)
class Deployment:
    """The result of one deployment: whether it changed the target and its log line."""

    changed: bool
    """Whether the target was written."""
    message: str
    """The single line the caller logs."""


def config_files(
    records: Sequence[UserRecord],
    users: Sequence[str],
    requested: Sequence[str],
) -> tuple[str, ...]:
    """Return the DSC files to apply, with each selected user's files appended.

    A per-user entry stays a plain file name under ``user/``: a separator or a
    ``..`` would let a registry entry name a file outside the directory the host
    owns, so it is refused rather than normalised.
    """
    effective = list(requested)
    for record in records:
        if record.name not in users:
            continue
        for name in record.dsc_config_files:
            if not name.strip():
                continue
            if "\\" in name or "/" in name or ".." in name:
                raise ConfigDeployError(
                    f"user '{record.name}' dscConfigFiles entry '{name}' contains "
                    "path separators or '..'; entries must be plain filenames "
                    "relative to the user/ directory"
                )
            candidate = f"user/{name}"
            if candidate not in effective:
                effective.append(candidate)
    return tuple(effective)


def deploy_writable_symlink(
    name: str,
    repo_root: Path,
    repo_rel_path: str,
    target_path: Path,
) -> Deployment:
    """Link ``target_path`` to the live repository file named by the arguments.

    The link is bidirectional, so the app writes into the repository. Which
    configs get this method is decided by the managed-symlink registry, so this
    function takes no writable flag and never hardens or unharden the link.
    """
    source_path = repo_root / repo_rel_path
    if not source_path.is_file():
        raise ConfigDeployError(
            f"Deploy-WritableSymlink ({name}): source not found at {source_path}"
        )
    fs.ensure_dir(target_path.parent)
    _remove_existing(target_path)
    _link(source_path, target_path)
    return Deployment(
        changed=True,
        message=f"{name}: symlinked {target_path} → {source_path}",
    )


def deploy_user_writable_symlink(
    name: str,
    user: str,
    config_name: str,
    relative_path: str,
    repo_root: Path,
    target_path: Path,
) -> Deployment:
    """Link ``target_path`` to the overlay file the resolver names for ``user``.

    This is the writable symlink of :func:`deploy_writable_symlink` with the
    source path resolved from ``src/users/``, so a caller never hardcodes a
    ``src/users/default`` path.
    """
    source_path = resolve_user_config_file(user, config_name, relative_path, repo_root)
    repo_rel_path = source_path.relative_to(repo_root).as_posix()
    return deploy_writable_symlink(name, repo_root, repo_rel_path, target_path)


def deploy_read_only(
    name: str,
    repo_root: Path,
    repo_rel_path: str,
    target_path: Path,
    *,
    skip_if_identical: bool = False,
) -> Deployment:
    """Copy the repository file onto ``target_path`` and mark it read-only.

    ``skip_if_identical`` leaves a target whose text already matches the source
    alone, and reports no change.
    """
    source_path = repo_root / repo_rel_path
    if not source_path.is_file():
        raise ConfigDeployError(
            f"Deploy-ReadOnly ({name}): source not found at {source_path}"
        )
    fs.ensure_dir(target_path.parent)
    if (
        skip_if_identical
        and target_path.is_file()
        and fs.read_text(source_path) == fs.read_text(target_path)
    ):
        return Deployment(
            changed=False,
            message=f"{name}: no change needed at {target_path}",
        )
    _make_writable(target_path)
    shutil.copyfile(source_path, target_path)
    target_path.chmod(_READ_ONLY)
    return Deployment(
        changed=True,
        message=f"{name}: deployed read-only {target_path}",
    )


def deploy_merge(
    name: str,
    target_path: Path,
    managed_settings: Mapping[str, object],
    merge_mode: Literal["json", "ini"],
    *,
    path: Sequence[str] = (),
    section: str = "setting",
) -> Deployment:
    """Merge ``managed_settings`` into the app-owned config at ``target_path``.

    ``"json"`` replaces the named keys and keeps every unmanaged one, descending
    ``path`` first so a nested node such as ``instances/Default`` is reachable;
    ``"ini"`` upserts the named keys inside ``section`` and keeps every other
    line.

    A value of ``None`` removes the key instead of writing it, and the removal
    prunes a node or a whole file the deletion emptied.
    """
    fs.ensure_dir(target_path.parent)
    if merge_mode == "json":
        _merge_json(target_path, managed_settings, path)
        return Deployment(
            changed=True,
            message=f"{name}: merged JSON keys into {target_path}",
        )
    _merge_ini(target_path, managed_settings, section)
    return Deployment(
        changed=True,
        message=f"{name}: merged INI [setting] into {target_path}",
    )


def _merge_json(
    target_path: Path, managed_settings: Mapping[str, object], path: Sequence[str]
) -> None:
    """Write ``target_path`` with the managed keys replaced and the rest kept.

    A key mapped to ``None`` is removed, and the node or file that removal
    emptied goes with it.
    """
    existing: dict[str, object] = {}
    if target_path.is_file():
        raw = fs.read_text(target_path)
        if raw.strip():
            document = json.loads(raw)
            if not isinstance(document, dict):
                raise ValueError(
                    f"Deploy-Merge: JSON target is not an object at {target_path}"
                )
            existing = cast("dict[str, object]", document)
    node = _descend(existing, path, target_path)
    removals = {key for key, value in managed_settings.items() if value is None}
    for key, value in managed_settings.items():
        if value is not None:
            node[key] = value
    for key in removals:
        node.pop(key, None)
    if removals:
        pruned = _prune(existing, path)
        if pruned and not existing:
            _remove_existing(target_path)
            return
    fs.write_text(
        target_path,
        json.dumps(existing, ensure_ascii=False, separators=(",", ":")),
    )


def _descend(
    existing: dict[str, object], path: Sequence[str], target_path: Path
) -> dict[str, object]:
    """Return the mapping at ``path``, creating it when absent.

    Raises:
        TypeError: When a segment exists but does not hold a mapping, because
            replacing it would discard sibling state the caller did not name.
    """
    node = existing
    for segment in path:
        current = node.setdefault(segment, {})
        if not isinstance(current, dict):
            raise TypeError(
                f"Deploy-Merge: {target_path} holds {segment!r} that is not an "
                "object, so the managed keys cannot be merged beneath it"
            )
        node = cast("dict[str, object]", current)
    return node


def _prune(existing: dict[str, object], path: Sequence[str]) -> bool:
    """Drop the empty nodes ``path`` names, innermost first.

    Returns whether the root mapping was itself emptied.
    """
    node = existing
    chain: list[dict[str, object]] = [existing]
    for segment in path:
        current = node.get(segment)
        if not isinstance(current, dict):
            return False
        node = cast("dict[str, object]", current)
        chain.append(node)
    for depth in range(len(path), 0, -1):
        if chain[depth]:
            return False
        parent = chain[depth - 1]
        parent.pop(path[depth - 1], None)
    return not chain[0]


def _merge_ini(
    target_path: Path, managed_settings: Mapping[str, object], section: str
) -> None:
    """Upsert the managed keys inside ``section``, appending the section if absent.

    Unmanaged lines inside the section survive, and managed keys keep their
    existing order. A ``None`` value renders as an empty assignment, because an
    INI key line carries meaning that removing it would lose.
    """
    lines = fs.read_text(target_path).splitlines() if target_path.is_file() else []
    header = f"[{section}]"
    start = -1
    end = len(lines)
    for index, line in enumerate(lines):
        if line.strip() == header:
            start = index
        elif start >= 0 and _SECTION_HEADER.match(line):
            end = index
            break
    if start < 0:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(header)
        start = len(lines) - 1
        end = len(lines)
    body = lines[start + 1 : end]
    for key, value in managed_settings.items():
        body = _upsert_ini_key(body, key, value)
    lines[start + 1 : end] = body
    fs.write_text(target_path, "\n".join(lines) + "\n")


def _upsert_ini_key(body: list[str], key: str, value: object) -> list[str]:
    """Set or remove ``key``'s line inside one section body, keeping its order."""
    updated: list[str] = []
    seen = False
    for line in body:
        current = line.split("=", 1)[0].strip()
        if current != key:
            updated.append(line)
            continue
        seen = True
        updated.append(f"{key}={_ini_value(value)}")
    if not seen:
        updated.append(f"{key}={_ini_value(value)}")
    return updated


def _ini_value(value: object) -> str:
    """Render ``value`` for an INI ``key=value`` assignment."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value)


def _remove_existing(target_path: Path) -> None:
    """Remove whatever the target holds so the link can take its place."""
    if target_path.is_symlink():
        target_path.unlink()
    elif target_path.is_dir():
        shutil.rmtree(target_path)
    elif target_path.exists():
        _make_writable(target_path)
        target_path.unlink()


def _make_writable(path: Path) -> None:
    """Make ``path`` writable so an unlink can remove it."""
    if not path.exists():
        return
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


def _link(source_path: Path, target_path: Path) -> None:
    """Create ``target_path`` as a symlink to ``source_path``.

    WHY: this is the Windows-only step, because creating a symlink needs
    Developer Mode; every decision about whether to link stays with the caller.
    """
    target_path.symlink_to(source_path)

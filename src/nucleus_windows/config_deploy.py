"""Deploying managed configs on Windows, in config-policy priority order.

These are the four ``Deploy-*`` functions of
``src/platforms/Windows/modules/ConfigHelpers.ps1``. The three methods differ in
how the target carries the source: a writable symlink (method 1, the default),
a read-only copy (method 2, the fallback), or a merge into the app-owned file.
Every deployment returns :class:`Deployment` carrying ``changed`` and
``message``, so callers log uniformly.

Symlinks need Developer Mode, enabled through
``Microsoft.Windows.Settings/DeveloperMode`` in ``system.dsc.yml``.
"""

import json
import re
import shutil
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from nucleus.core import fs
from nucleus_windows.config_resolve import resolve_user_config_file

"""Public API of this module."""
__all__ = (
    "ConfigDeployError",
    "Deployment",
    "deploy_merge",
    "deploy_read_only",
    "deploy_user_writable_symlink",
    "deploy_writable_symlink",
)

"""The mode a read-only deployment carries, as the ReadOnly attribute did."""
_READ_ONLY = 0o444

"""The INI section header the merge owns."""
_SETTING_SECTION = "[setting]"

"""The INI section header that the merge rewrites in place."""
_SETTING_HEADER = re.compile(r"^\[setting\]$")

"""Any other INI section header, which ends the merged section."""
_SECTION_HEADER = re.compile(r"^\[.*\]$")


class ConfigDeployError(Exception):
    """A deployment whose source is missing or whose merge cannot be written."""


@dataclass(frozen=True, slots=True)
class Deployment:
    """What one deployment did, returned instead of the original's hashtable."""

    changed: bool
    """Whether the target was written."""
    message: str
    """The single line the caller logs."""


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
    if skip_if_identical and target_path.is_file():
        if fs.read_text(source_path) == fs.read_text(target_path):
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
) -> Deployment:
    """Merge ``managed_settings`` into the app-owned config at ``target_path``.

    ``"json"`` replaces the named top-level keys and keeps every unmanaged one;
    ``"ini"`` rewrites the ``[setting]`` section and keeps every other section.
    """
    fs.ensure_dir(target_path.parent)
    if merge_mode == "json":
        _merge_json(target_path, managed_settings)
        return Deployment(
            changed=True,
            message=f"{name}: merged JSON keys into {target_path}",
        )
    _merge_ini(target_path, managed_settings)
    return Deployment(
        changed=True,
        message=f"{name}: merged INI [setting] into {target_path}",
    )


def _merge_json(target_path: Path, managed_settings: Mapping[str, object]) -> None:
    """Write ``target_path`` with the managed keys replaced and the rest kept."""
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
    existing.update(managed_settings)
    fs.write_text(
        target_path,
        json.dumps(existing, ensure_ascii=False, separators=(",", ":")),
    )


def _merge_ini(target_path: Path, managed_settings: Mapping[str, object]) -> None:
    """Rewrite the ``[setting]`` section of ``target_path``, appending it if absent."""
    lines = fs.read_text(target_path).splitlines() if target_path.is_file() else []
    section_index = -1
    section_end = len(lines)
    for index, line in enumerate(lines):
        if _SETTING_HEADER.match(line):
            section_index = index
        elif section_index >= 0 and _SECTION_HEADER.match(line):
            section_end = index
            break
    new_lines = [_SETTING_SECTION]
    new_lines.extend(
        f"{key}={_ini_value(value)}" for key, value in managed_settings.items()
    )
    if section_index >= 0:
        lines = lines[:section_index] + new_lines + lines[section_end:]
    else:
        if lines and lines[-1] != "":
            lines.append("")
        lines += new_lines
    fs.write_text(target_path, "\n".join(lines) + "\n")


def _ini_value(value: object) -> str:
    """Render ``value`` the way the original's per-type branch did."""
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
    """Clear ``path``'s write mode, as removing with ``-Force`` did."""
    if not path.exists():
        return
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


def _link(source_path: Path, target_path: Path) -> None:
    """Create ``target_path`` as a symlink to ``source_path``.

    WHY: this is the Windows-only step, because creating a symlink needs
    Developer Mode; every decision about whether to link stays with the caller.
    """
    target_path.symlink_to(source_path)

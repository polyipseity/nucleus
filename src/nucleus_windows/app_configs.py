"""Merge the managed subset of each app's own config, per managed user.

Obsidian, Picard, and RimSort all store runtime state beside the settings the
repository manages, so the file is merged rather than linked. Only the declared
keys are written; everything the app owns survives, including tokens and window
state that a copy would clobber.
"""

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nucleus.core import output, user_overlay
from nucleus.core.output import Level
from nucleus_windows import config_deploy

"""Public API of this module."""
__all__ = ("MERGES", "Merge", "MergeError", "converge")

"""The two merge shapes ``deploy_merge`` accepts."""
type MergeMode = Literal["json", "ini"]


class MergeError(RuntimeError):
    """A managed merge could not be applied."""


@dataclass(frozen=True, slots=True)
class Merge:
    """One app config and the keys the repository manages inside it."""

    name: str
    """The command name every line reports under."""

    environment: str
    """The variable the file's directory hangs off."""

    relative: str
    """The file path inside that directory."""

    mode: MergeMode
    """How the managed keys are merged."""

    command: str
    """The tool this config belongs to, for the diagnostics."""

    source_name: str = ""
    """The user-config overlay directory; defaults to ``name`` when empty."""

    source_relative: str = ""
    """The overlay file inside that directory; defaults to the target's leaf."""

    section: str = "setting"
    """The INI section the managed keys live in."""

    path: tuple[str, ...] = ()
    """The JSON path the managed keys live under; empty means top level."""

    host_overlay: str = ""
    """The per-host overlay file, merged over the base when it exists."""


"""The app configs this step merges, in the order the scripts ran."""
MERGES: tuple[Merge, ...] = (
    Merge(
        name="obsidian",
        environment="APPDATA",
        relative="obsidian/obsidian.json",
        mode="json",
        command="Obsidian",
        source_relative="obsidian.json",
    ),
    Merge(
        name="picard",
        environment="APPDATA",
        relative="MusicBrainz/Picard.ini",
        mode="ini",
        command="Picard",
        source_relative="Picard.ini",
        section="setting",
    ),
    Merge(
        name="rimsort",
        environment="LOCALAPPDATA",
        relative="RimSort/settings.json",
        mode="json",
        command="RimSort",
        source_relative="rimsort.json",
        path=("instances", "Default"),
        host_overlay="*.rimsort.json",
    ),
)


def converge(
    managed: Mapping[str, Mapping[str, object] | Sequence[str] | None],
    *,
    enabled: bool,
    user: str,
    home: Path,
    repo_root: Path,
    host: str = "",
) -> tuple[Path, ...]:
    """Merge or clear the managed keys of every selected app for one user.

    ``managed`` maps a merge name to the keys it owns, or to ``None`` to manage
    every key the selected app's overlay declares; a merge name it omits is
    skipped, so a caller can select one app. Each app's keys are read from that
    user's overlay file, under ``repo_root``.

    Raises:
        MergeError: When a declared app has no managed keys, its declaration is
            invalid, its overlay cannot be read, or its merge fails.
    """
    changed: list[Path] = []
    for merge in MERGES:
        if merge.name not in managed:
            continue
        declared = managed[merge.name]
        target = _destination(merge, home)
        try:
            settings = _settings_for(merge, user, repo_root, host)
        except (
            OSError,
            ValueError,
            user_overlay.ConfigResolveError,
        ) as error:
            raise MergeError(
                f"{merge.name}: cannot read overlay for {target}: {error}"
            ) from error
        if declared is None:
            selected = settings
        else:
            try:
                selected = _declared_settings(merge, declared, settings)
            except (TypeError, ValueError) as error:
                raise MergeError(
                    f"{merge.name}: invalid managed declaration: {error}"
                ) from error
        try:
            config_deploy.deploy_merge(
                merge.name,
                target,
                selected if enabled else {key: None for key in selected},
                merge.mode,
                path=merge.path,
                section=merge.section,
            )
        except (
            OSError,
            TypeError,
            config_deploy.ConfigDeployError,
            ValueError,
        ) as error:
            raise MergeError(
                f"{merge.name}: cannot merge into {target}: {error}"
            ) from error
        _report(merge.name, f"merged {merge.relative} for {user}")
        changed.append(target)
    return tuple(changed)


def _declared_settings(
    merge: Merge,
    declaration: Sequence[str] | Mapping[str, object],
    settings: Mapping[str, object],
) -> dict[str, object]:
    """Return the declared keys with the overlay's values where it carries them.

    WHY the overlay wins: the declaration names which keys are managed, while
    the overlay file carries their values, so a name-only declaration selects
    keys without erasing the overlay.
    """
    named = _keys_or_error(merge, declaration)
    return {**named, **{key: settings[key] for key in named if key in settings}}


def _keys_or_error(
    merge: Merge, declaration: Sequence[str] | Mapping[str, object]
) -> dict[str, object]:
    """Return the declared keys, refusing an empty declaration."""
    keys = keys_for(declaration)
    if not keys:
        raise MergeError(f"{merge.name}: no managed keys were declared")
    return keys


def _settings_for(
    merge: Merge, user: str, repo_root: Path, host: str
) -> dict[str, object]:
    """Return the keys the user's overlay declares, with any host overlay applied."""
    directory = merge.source_name or merge.name
    relative = merge.source_relative or Path(merge.relative).name
    source = user_overlay.resolve_user_config_file(user, directory, relative, repo_root)
    settings = _read_overlay(merge, source)
    if merge.host_overlay and host:
        entry = user_overlay.resolve_user_config_first_level_entry(
            user, directory, merge.host_overlay.replace("*", host), repo_root
        )
        if entry.is_file():
            settings = {**settings, **_read_overlay(merge, entry)}
    return settings


def _read_overlay(merge: Merge, source: Path) -> dict[str, object]:
    """Read one overlay file as the mapping its merge mode carries.

    Raises:
        MergeError: When the overlay's shape does not match what the mode merges.
    """
    if merge.mode == "json":
        loaded = json.loads(source.read_text())
        if not isinstance(loaded, dict):
            raise MergeError(f"{merge.name}: {source} is not a JSON object")
        return {str(key): value for key, value in loaded.items()}
    settings: dict[str, object] = {}
    in_section = False
    for line in source.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == f"[{merge.section}]"
            continue
        if in_section and "=" in stripped:
            key, value = stripped.split("=", 1)
            settings[key.strip()] = value.strip()
    return settings


def _destination(merge: Merge, home: Path) -> Path:
    """Return the file the merge writes for a user, inside that user's home.

    Raises:
        MergeError: When the app's declared environment names no directory.
    """
    relative = {"APPDATA": "AppData/Roaming", "LOCALAPPDATA": "AppData/Local"}.get(
        merge.environment
    )
    if relative is None:
        raise MergeError(f"{merge.name}: unsupported environment {merge.environment!r}")
    return home / relative / merge.relative


def keys_for(declaration: Sequence[str] | Mapping[str, object]) -> dict[str, object]:
    """Return the managed mapping for one declaration.

    A declaration of names only carries no values, so every key maps to ``None``
    and the merge removes it.
    """
    if isinstance(declaration, Mapping):
        return {str(key): value for key, value in declaration.items()}
    return {str(key): None for key in declaration}


def _report(command: str, message: str, level: Level | None = None) -> None:
    """Write one console line for ``message``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

"""Merge the managed subset of each app's own config, per managed user.

Obsidian, Picard, and RimSort all store runtime state beside the settings the
repository manages, so the file is merged rather than linked. Only the declared
keys are written; everything the app owns survives, including tokens and window
state that a copy would clobber.
"""

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nucleus.core import output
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


"""The app configs this step merges, in the order the scripts ran."""
MERGES: tuple[Merge, ...] = (
    Merge(
        name="obsidian",
        environment="APPDATA",
        relative="obsidian/obsidian.json",
        mode="json",
        command="Obsidian",
    ),
    Merge(
        name="picard",
        environment="APPDATA",
        relative="MusicBrainz/Picard.ini",
        mode="ini",
        command="Picard",
    ),
    Merge(
        name="rimsort",
        environment="LOCALAPPDATA",
        relative="RimSort/settings.json",
        mode="json",
        command="RimSort",
    ),
)


def converge(
    managed: Mapping[str, Mapping[str, object]],
    *,
    enabled: bool,
    environ: Mapping[str, str],
) -> tuple[Path, ...]:
    """Merge or clear the managed keys of every declared app.

    ``managed`` maps a merge name to the keys it owns, so the declaration stays
    data and a caller can supply a per-host value without a second table.

    Raises:
        MergeError: When a declared app has no managed keys or needs a variable
            that is unset.
    """
    changed: list[Path] = []
    for merge in MERGES:
        settings = managed.get(merge.name)
        if settings is None:
            raise MergeError(f"{merge.name}: no managed keys were declared")
        root = environ.get(merge.environment)
        if not root:
            raise MergeError(
                f"{merge.name}: {merge.environment} is unset, so {merge.relative} "
                "has no destination"
            )
        target = Path(root) / merge.relative
        if not enabled:
            if not target.is_file():
                continue
            try:
                cleared = {str(key): None for key in settings}
                config_deploy.deploy_merge(merge.name, target, cleared, merge.mode)
            except (OSError, config_deploy.ConfigDeployError) as error:
                raise MergeError(
                    f"{merge.name}: cannot clear {target}: {error}"
                ) from error
            _report(merge.name, f"cleared the managed keys from {target}")
            changed.append(target)
            continue
        try:
            deployed = config_deploy.deploy_merge(
                merge.name, target, settings, merge.mode
            )
        except (OSError, config_deploy.ConfigDeployError) as error:
            raise MergeError(
                f"{merge.name}: cannot merge into {target}: {error}"
            ) from error
        _report(merge.name, deployed.message)
        changed.append(target)
    return tuple(changed)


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

"""Deploy the user-scope config files as writable symlinks.

Each entry is one file the repository owns and the user may edit in place, which
is the same contract the POSIX side gives through ``seed-writable-symlink.sh``.
The declaration is data, so a new file is one table row rather than a new script.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output
from nucleus.core.output import Level
from nucleus_windows import config_deploy, config_resolve

"""Public API of this module."""
__all__ = ("Config", "CONFIGS", "ConfigError", "sync_all", "sync_one")


class ConfigError(RuntimeError):
    """A config file could not be deployed or removed."""


@dataclass(frozen=True, slots=True)
class Config:
    """One repository-managed config file and where the user sees it."""

    name: str
    """The command name every line reports under."""

    config: str
    """The per-user config directory under ``src/users/<user>/``."""

    source: str
    """The file name inside that directory."""

    target: str
    """The destination relative to the user's profile directory."""

    environment: str = "USERPROFILE"
    """The variable the destination is relative to."""


"""The files this step deploys, in the order the scripts ran."""
CONFIGS: tuple[Config, ...] = (
    Config(
        name="bun",
        config="bun",
        source="bunfig.toml",
        target=".bunfig.toml",
    ),
    Config(
        name="direnv",
        config="direnv",
        source="direnv.toml",
        target=".config/direnv/direnv.toml",
    ),
    Config(
        name="nextest",
        config="nextest",
        source="config.toml",
        target=".config/nextest/config.toml",
    ),
    Config(
        name="starship",
        config="starship",
        source="starship.toml",
        target=".config/starship.toml",
    ),
    Config(
        name="rumdl",
        config="rumdl",
        source="rumdl.toml",
        target="rumdl/rumdl.toml",
        environment="APPDATA",
    ),
    Config(
        name="srt",
        config="srt",
        source="settings.json",
        target=".srt-settings.json",
    ),
    Config(
        name="uv",
        config="uv",
        source="uv.toml",
        target="uv/uv.toml",
        environment="APPDATA",
    ),
)


def sync_all(
    user: str,
    repo_root: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str],
) -> tuple[Path, ...]:
    """Deploy or remove every config, returning the paths that changed.

    ``enabled`` false removes the deployed links instead, because a file left
    behind would keep directing the tool at a repository the user no longer
    manages here.
    """
    changed: list[Path] = []
    for config in CONFIGS:
        target = _target(config, environ)
        if not enabled:
            if target.is_symlink() or target.exists():
                target.unlink()
                _report(config.name, None, f"removed {target}")
                changed.append(target)
            continue
        try:
            deployed = config_deploy.deploy_user_writable_symlink(
                config.name, user, config.config, config.source, repo_root, target
            )
        except (
            OSError,
            config_deploy.ConfigDeployError,
            config_resolve.ConfigResolveError,
        ) as error:
            raise ConfigError(
                f"{config.name}: could not deploy {target}: {error}"
            ) from error
        _report(config.name, None, deployed.message)
        changed.append(target)
    return tuple(changed)


def sync_one(
    config: Config,
    user: str,
    repo_root: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str],
) -> Path | None:
    """Deploy or remove one config, returning the path that changed."""
    target = _target(config, environ)
    if not enabled:
        if target.is_symlink() or target.exists():
            target.unlink()
            _report(config.name, None, f"removed {target}")
            return target
        return None
    deployed = config_deploy.deploy_user_writable_symlink(
        config.name, user, config.config, config.source, repo_root, target
    )
    _report(config.name, None, deployed.message)
    return target


def _target(config: Config, environ: Mapping[str, str]) -> Path:
    """Return the absolute destination, creating nothing.

    Raises:
        ConfigError: When the variable the destination hangs off is unset, so a
            missing profile is never quietly replaced with the current one.
    """
    root = environ.get(config.environment)
    if not root:
        raise ConfigError(
            f"{config.name}: {config.environment} is unset, so {config.target} "
            "has no destination"
        )
    return Path(root) / config.target


def _report(command: str, level: Level | None, message: str) -> None:
    """Write one console line for ``message`` at ``level``."""
    output.emit(
        command,
        message,
        level=level,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

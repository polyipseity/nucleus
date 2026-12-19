"""Deploy the user-scope config files as writable symlinks.

Each entry is one file the repository owns and the user may edit in place, which
is the same contract the POSIX side gives through
``nucleus utils symlinks seed-writable``.
The declaration is data, so a new file is one table row rather than a new script.
"""

import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from nucleus.core import output, user_overlay
from nucleus.core.output import Level
from nucleus_windows import config_deploy

"""Public API of this module."""
__all__ = ("CONFIGS", "Config", "ConfigError", "sync_all", "sync_one")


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
    """The destination relative to the variable's directory."""

    environment: str = "USERPROFILE"
    """The variable the destination is relative to."""

    extra: tuple[tuple[str, str], ...] = ()
    """Further ``(source, target)`` pairs deployed beside the first.

    A config that owns several files declares them here, so one row covers one
    directory instead of one row per file.
    """


"""The files this step deploys, in the order the scripts ran."""
CONFIGS: tuple[Config, ...] = (
    Config(
        name="bun",
        config="bun",
        source="bunfig.toml",
        target=".bunfig.toml",
    ),
    Config(
        name="claude",
        config="claude",
        source="settings.json",
        target=".claude/settings.json",
        extra=(
            (
                ".claude-plugin/marketplace.json",
                ".claude/.claude-plugin/marketplace.json",
            ),
            ("plugins/nucleus-prompt-tools", ".claude/plugins/nucleus-prompt-tools"),
        ),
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
        try:
            touched = sync_one(
                config, user, repo_root, enabled=enabled, environ=environ
            )
        except (
            OSError,
            config_deploy.ConfigDeployError,
            user_overlay.ConfigResolveError,
        ) as error:
            raise ConfigError(f"{config.name}: could not deploy: {error}") from error
        if touched is not None:
            changed.append(touched)
    return tuple(changed)


def sync_one(
    config: Config,
    user: str,
    repo_root: Path,
    *,
    enabled: bool,
    environ: Mapping[str, str],
) -> Path | None:
    """Deploy or remove one config, returning its first destination.

    Raises:
        ConfigError: When a source is missing, so a declaration with no file
            behind it fails instead of leaving a half-deployed config.
    """
    root = _root(config, environ)
    targets = [(config.source, root / config.target)] + [
        (source, root / target) for source, target in config.extra
    ]
    first: Path | None = None
    for source, target in targets:
        first = first or target
        if not enabled:
            if target.is_symlink() or target.exists():
                _remove(target)
                _report(config.name, None, f"removed {target}")
            continue
        if not target.is_symlink() or target.resolve() != _source(
            config, user, repo_root, source
        ):
            deployed = config_deploy.deploy_user_writable_symlink(
                config.name, user, config.config, source, repo_root, target
            )
            _report(config.name, None, deployed.message)
    return first


def _root(config: Config, environ: Mapping[str, str]) -> Path:
    """Return the directory the config's destinations hang off.

    Raises:
        ConfigError: When that variable is unset, so a missing profile is never
            quietly replaced with the current one.
    """
    root = environ.get(config.environment)
    if not bool(root):
        raise ConfigError(
            f"{config.name}: {config.environment} is unset, so {config.target} "
            "has no destination"
        )
    return Path(root)


def _source(config: Config, user: str, repo_root: Path, relative: str) -> Path:
    """Return the file the overlay resolves for one entry of ``config``."""
    return user_overlay.resolve_user_config_file(
        user, config.config, relative, repo_root
    )


def _remove(target: Path) -> None:
    """Remove ``target`` whether it is a file, a directory, or a broken link."""
    if target.is_symlink() or target.is_file():
        target.unlink()
    else:
        shutil.rmtree(target)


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

"""iCloud exclusion hooks for the interactive zsh shell.

The zsh shim exports the configured excluded names and managed roots and
forwards hook events and created-directory arguments to ``nucleus utils shell``. This
module owns the managed-root scope check, the directory walks, and the xattr
probe and write so no policy lives in zsh.
"""

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nucleus_logs import activity
from nucleus_macos import _support, icloud_exclusions

"""Public API of this module."""
__all__ = (
    "EXCLUDED_NAMES_VARIABLE",
    "MANAGED_ROOTS_VARIABLE",
    "Config",
    "ConfigError",
    "is_managed_path",
    "load_config",
    "mark_path",
    "normalize_path",
    "run_hook",
    "run_mkdir_mark",
    "scan_immediate",
    "scan_recursive",
)

"""Environment variable carrying the JSON array of excluded directory names."""
EXCLUDED_NAMES_VARIABLE = "NUCLEUS_ICLOUD_EXCLUDED_NAMES"

"""Environment variable carrying the JSON array of managed roots relative to home."""
MANAGED_ROOTS_VARIABLE = "NUCLEUS_ICLOUD_MANAGED_ROOTS"

"""The iCloud activity integration name."""
_INTEGRATION = "iCloud"

"""The structured iCloud activity event log identity."""
_EVENT_LOG = "shell-iCloud.events"


class ConfigError(Exception):
    """Malformed iCloud hook configuration."""


@dataclass(frozen=True, slots=True)
class Config:
    """The excluded directory names and managed roots the hooks scan for."""

    excluded_names: frozenset[str]
    managed_roots: tuple[str, ...]


def _decode_array(variable: str, raw: str) -> tuple[str, ...]:
    """Decode one JSON array of strings, raising ConfigError on another shape."""
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as cause:
        raise ConfigError(f"{variable}: invalid JSON, {cause}") from cause
    if not isinstance(decoded, list):
        raise ConfigError(f"{variable}: expected a JSON array of strings")
    items: list[str] = []
    for item in decoded:
        if not isinstance(item, str):
            raise ConfigError(f"{variable}: expected a JSON array of strings")
        items.append(item)
    return tuple(items)


def load_config(environment: Mapping[str, str] | None = None) -> Config | None:
    """Read the hook configuration from the environment, or None when absent."""
    source = os.environ if environment is None else environment
    raw_names = source.get(EXCLUDED_NAMES_VARIABLE)
    raw_roots = source.get(MANAGED_ROOTS_VARIABLE)
    if raw_names is None or raw_names == "" or raw_roots is None or raw_roots == "":
        return None
    names = _decode_array(EXCLUDED_NAMES_VARIABLE, raw_names)
    roots = _decode_array(MANAGED_ROOTS_VARIABLE, raw_roots)
    return Config(excluded_names=frozenset(names), managed_roots=roots)


def normalize_path(cwd: Path, candidate: str | Path) -> Path:
    """Return ``candidate`` normalized lexically, relative to ``cwd`` when needed."""
    raw = Path(candidate)
    joined = raw if raw.is_absolute() or raw.as_posix().startswith("/") else cwd / raw
    return Path(os.path.normpath(joined))


def _root_paths(config: Config, home: Path) -> tuple[Path, ...]:
    """Return the absolute managed root paths relative to ``home``."""
    roots: list[Path] = []
    for root in config.managed_roots:
        if not root or root.startswith("/") or Path(root).is_absolute():
            continue
        roots.append(normalize_path(home, root))
    return tuple(roots)


def is_managed_path(path: Path, config: Config, home: Path) -> bool:
    """Return whether ``path`` equals or lies below a configured managed root."""
    normalized = Path(os.path.normpath(path))
    return any(normalized.is_relative_to(root) for root in _root_paths(config, home))


def _reporter() -> activity.Reporter:
    """Return the iCloud reporter with its structured event log."""
    return activity.Reporter(_INTEGRATION, _EVENT_LOG)


def _plain_reporter() -> activity.Reporter:
    """Return the iCloud reporter that writes only plain log lines."""
    return activity.Reporter(_INTEGRATION)


def _mark_target(
    path: Path, reporter: activity.Reporter
) -> Literal["changed", "unchanged", "error"]:
    """Mark one eligible directory and report its plain and target outcome."""
    attribute = icloud_exclusions.ATTRIBUTE
    probe = _support.capture(
        (_support.XATTR, "-p", attribute, str(path)), label=_INTEGRATION
    )
    if probe.stdout.strip() == "1":
        message = f"unchanged {path}"
        record = reporter.target(str(path), "unchanged", message=message)
        reporter.record(record, message=message, show=False)
        return "unchanged"
    written = _support.capture(
        (_support.XATTR, "-w", attribute, "1", str(path)), label=_INTEGRATION
    )
    if written.returncode == 0:
        message = f"marked {path}"
        record = reporter.target(str(path), "changed", message=message)
        reporter.record(record, message=message, show=True)
        return "changed"
    message = f"failed to mark iCloud exclusion for {path}"
    record = reporter.target(str(path), "error", message=message)
    reporter.record(record, message=message, show=True)
    return "error"


def mark_path(path: Path, config: Config, home: Path) -> None:
    """Mark one directory when it is managed and its basename is excluded."""
    normalized = Path(os.path.normpath(path))
    if not is_managed_path(normalized, config, home):
        return
    if normalized.name not in config.excluded_names:
        return
    _mark_target(normalized, _reporter())


def _child_directories(directory: Path) -> tuple[Path, ...]:
    """Return real child directories of ``directory`` without following symlinks."""
    children: list[Path] = []
    # WHY ignore scandir errors: an unreadable directory is skipped so one
    # permission failure does not abort the rest of the tree walk.
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        children.append(Path(entry.path))
                except OSError:
                    continue
    except OSError:
        return ()
    return tuple(children)


def _normalized_root(root: Path) -> Path:
    """Return ``root`` normalized against the current directory when relative."""
    return normalize_path(Path.cwd(), root)


def scan_recursive(root: Path, config: Config, home: Path) -> None:
    """Mark matching directories under ``root``, pruning matched directories."""
    if not config.excluded_names:
        return
    normalized = _normalized_root(root)
    if (
        not is_managed_path(normalized, config, home)
        or normalized.is_symlink()
        or not normalized.is_dir()
    ):
        return
    scan_reporter = _reporter()
    activity.append_event(_EVENT_LOG, scan_reporter.scan("start", roots=1))
    plain = _plain_reporter()
    changed = 0
    unchanged = 0
    errors = 0
    stack: list[Path] = [normalized]
    while stack:
        directory = stack.pop()
        if directory.name in config.excluded_names:
            outcome = _mark_target(directory, plain)
            if outcome == "changed":
                changed += 1
            elif outcome == "unchanged":
                unchanged += 1
            else:
                errors += 1
            continue
        stack.extend(_child_directories(directory))
    activity.append_event(
        _EVENT_LOG,
        scan_reporter.scan(
            "end",
            roots=1,
            scanned=changed + unchanged + errors,
            changed=changed,
            unchanged=unchanged,
            errors=errors,
        ),
    )


def scan_immediate(root: Path, config: Config, home: Path) -> None:
    """Mark matching directories in ``root`` and its immediate children."""
    if not config.excluded_names:
        return
    normalized = _normalized_root(root)
    if (
        not is_managed_path(normalized, config, home)
        or normalized.is_symlink()
        or not normalized.is_dir()
    ):
        return
    mark_path(normalized, config, home)
    for child in _child_directories(normalized):
        mark_path(child, config, home)


def _hook_config(environment: Mapping[str, str] | None) -> Config | None:
    """Load configuration, reporting malformed values as a hook error."""
    try:
        return load_config(environment)
    except ConfigError as cause:
        _reporter().error(str(cause))
        return None


def run_hook(
    event: str,
    pwd: Path,
    *,
    environment: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> int:
    """Run the iCloud scan for one zsh hook event and return status 0."""
    config = _hook_config(environment)
    if config is None or not config.excluded_names:
        return 0
    home_path = _support.home() if home is None else home
    if event == "precmd":
        scan_immediate(pwd, config, home_path)
    elif event in ("startup", "chpwd"):
        scan_recursive(pwd, config, home_path)
    return 0


def run_mkdir_mark(
    cwd: Path,
    args: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> int:
    """Mark matching existing directories created by mkdir; never runs mkdir."""
    candidates = [arg for arg in args if not arg.startswith("-") and arg != ""]
    if not candidates:
        return 0
    config = _hook_config(environment)
    if config is None or not config.excluded_names:
        return 0
    home_path = _support.home() if home is None else home
    for arg in candidates:
        target = normalize_path(cwd, arg)
        if target.is_dir():
            mark_path(target, config, home_path)
    return 0

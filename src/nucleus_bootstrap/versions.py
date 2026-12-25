"""The bootstrap dependency pins, read from the flat per-platform env files.

The env files are the single declaration of bootstrap membership: a tool is a
bootstrap dependency if and only if it has a key in
``src/bootstrap/bootstrap.posix.env`` or ``bootstrap.windows.env`` for
provisioning, or in the shared ``bootstrap.check.env`` for check-only tools.
``scripts/`` carries a symlink to each so the entries read them without a
second copy. Both the flake and this module derive their lists from the same files,
so neither installer carries a list of its own.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from nucleus_bootstrap.console import BootstrapError

"""Public API of this module."""
__all__ = (
    "Versions",
    "is_entry_owned_tool",
    "is_nix_installer_key",
    "load",
    "managed_tool_version_pairs",
    "psgallery_minimums",
    "same_digest",
    "tool_for_key",
    "tool_scope",
)

"""The suffix each key may carry after its tool name."""
_SUFFIXES: tuple[str, ...] = (
    "_INSTALLER_DATE",
    "_INSTALLER_SHA256",
    "_INSTALLER_URL",
    "_VERSION",
    "_SCOPE",
    "_SHA256",
    "_URL",
)

"""Tool names whose pins are entry-owned, not managed bootstrap packages."""
_ENTRY_OWNED_TOOL_NAMES: frozenset[str] = frozenset({"uv"})

"""The pattern every non-comment env-file line must match."""
_KEY = re.compile(r"^NUCLEUS_[A-Z0-9_]+=.*$")


@dataclass(frozen=True, slots=True)
class Versions:
    """The parsed env files: both paths, every pin, and each file's keys in order."""

    path: Path
    check_path: Path
    values: Mapping[str, str]
    sections: Mapping[str, tuple[str, ...]]

    def required(self, key: str) -> str:
        """Return the non-empty value of ``key``, or abandon the run naming its file."""
        value = self.values.get(key)
        if value is None or not value:
            holder = self.check_path if key in self.sections["check"] else self.path
            raise BootstrapError(f"{key} missing in {holder}")
        return value

    def tool_version(self, tool: str) -> str:
        """Return the declared version of ``tool``."""
        key = f"NUCLEUS_{tool.replace('-', '_').upper()}_VERSION"
        return self.required(key)

    def keys(self, section: str) -> tuple[str, ...]:
        """Return the keys ``section`` declares, in file order."""
        return self.sections[section]


def load(directory: Path, platform: str) -> Versions:
    """Parse ``directory/bootstrap.<platform>.env`` and the shared check file.

    Raises:
        BootstrapError: When a file is missing or malformed, or when a key is
            declared in both the platform file and the shared check file.
    """
    path = directory / f"bootstrap.{platform}.env"
    check_path = directory / "bootstrap.check.env"
    provision, provision_keys = _read(path)
    check, check_keys = _read(check_path)
    overlap = sorted(set(provision) & set(check))
    if overlap:
        raise BootstrapError(
            f"{path}: bootstrap pin key {overlap[0]} is also declared in {check_path}"
        )
    return Versions(
        path=path,
        check_path=check_path,
        values=MappingProxyType({**provision, **check}),
        sections=MappingProxyType({"provision": provision_keys, "check": check_keys}),
    )


def _read(path: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    """Parse one flat env file into its values and declared keys in order."""
    if not path.is_file():
        raise BootstrapError(f"expected bootstrap versions file at {path}")
    values: dict[str, str] = {}
    keys: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if _KEY.fullmatch(line) is None:
            raise BootstrapError(f"{path}:{number}: invalid bootstrap pin line: {line}")
        key, _, value = line.partition("=")
        if key in values:
            raise BootstrapError(f"{path}:{number}: duplicate bootstrap pin key {key}")
        values[key] = value
        keys.append(key)
    return values, tuple(keys)


def same_digest(pinned: str, computed: str) -> bool:
    """Return whether ``pinned`` and ``computed`` name the same sha256 digest.

    A digest names bytes, not a spelling: the bootstrap env files write the
    GnuPG pin in upper case, and ``hashlib``'s ``hexdigest`` always yields
    lower case, so a digest that matches the download exactly still fails a
    comparison that reads the spelling. Every digest comparison in bootstrap
    goes through here.
    """
    return pinned.casefold() == computed.casefold()


def is_nix_installer_key(key: str) -> bool:
    """Return whether ``key`` declares the Nix installer rather than a tool."""
    return key.startswith("NUCLEUS_NIX_INSTALLER_")


def is_entry_owned_tool(tool: str) -> bool:
    """Return whether ``tool`` is entry-owned and not a managed bootstrap package."""
    return tool in _ENTRY_OWNED_TOOL_NAMES


def managed_tool_version_pairs(
    versions: Versions, section: str
) -> tuple[tuple[str, str], ...]:
    """Return managed ``(tool, version)`` pairs for ``section`` in file order.

    Nix installer keys and entry-owned tools are excluded. Each tool appears
    once at the version key that declares it.
    """
    seen: set[str] = set()
    pairs: list[tuple[str, str]] = []
    for key in versions.keys(section):
        if is_nix_installer_key(key):
            continue
        tool = tool_for_key(key)
        if is_entry_owned_tool(tool) or tool in seen:
            continue
        version_key = f"NUCLEUS_{tool.replace('-', '_').upper()}_VERSION"
        if version_key not in versions.values:
            continue
        seen.add(tool)
        pairs.append((tool, versions.required(version_key)))
    return tuple(pairs)


def psgallery_minimums(lockfile: Path) -> tuple[tuple[str, str], ...]:
    """Return ``(module, version)`` pairs from the lockfile psgallery section.

    A pin is either a version string or an object carrying ``version``. Pairs
    are returned in sorted module-name order for deterministic comparison.
    """
    data = json.loads(lockfile.read_text(encoding="utf-8"))
    psgallery = data.get("psgallery")
    if not isinstance(psgallery, dict):
        raise BootstrapError(f"expected psgallery mapping in {lockfile}")
    pairs: list[tuple[str, str]] = []
    for name, entry in psgallery.items():
        if isinstance(entry, str):
            version = entry
        elif isinstance(entry, dict) and isinstance(entry.get("version"), str):
            version = entry["version"]
        else:
            raise BootstrapError(f"expected psgallery version for {name} in {lockfile}")
        pairs.append((name, version))
    return tuple(sorted(pairs))


def tool_for_key(key: str) -> str:
    """Return the tool name ``key`` declares, as both scripts derived it."""
    name = key.removeprefix("NUCLEUS_")
    for suffix in _SUFFIXES:
        if name.endswith(suffix):
            name = name.removesuffix(suffix)
            break
    return name.lower().replace("_", "-")


def tool_scope(versions: Versions, tool: str) -> str | None:
    """Return the platform scope declared for ``tool``, or ``None`` when it has none."""
    key = f"NUCLEUS_{tool.replace('-', '_').upper()}_SCOPE"
    return versions.values.get(key)

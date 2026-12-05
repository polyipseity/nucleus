"""The bootstrap dependency pins, read from ``scripts/bootstrap-versions.env``.

The env file is the single declaration of bootstrap membership: a tool is a
bootstrap dependency if and only if it has a key there, split by section
markers into the POSIX and Windows families. Both the shell scripts and the
flake derive their lists from the same file, and this module reads it the way
``load_bootstrap_versions`` and ``bootstrap_section_keys`` did.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from nucleus_bootstrap.console import BootstrapError

"""Public API of this module."""
__all__ = (
    "CHECK_MARKERS",
    "MARKERS",
    "PROVISION_MARKERS",
    "Versions",
    "load",
    "tool_for_key",
    "tool_scope",
)

"""The section marker that opens each family and route section."""
MARKERS: Mapping[str, str] = MappingProxyType(
    {
        "posixProvision": "# --- PROVISION: POSIX -----------------------------------------------------",
        "posixCheck": "# --- CHECK-ONLY: POSIX ----------------------------------------------------",
        "windowsProvision": "# --- PROVISION: WINDOWS ---------------------------------------------------",
        "windowsCheck": "# --- CHECK-ONLY: WINDOWS --------------------------------------------------",
    }
)

"""The markers that open a PROVISION section."""
PROVISION_MARKERS: frozenset[str] = frozenset({"posixProvision", "windowsProvision"})

"""The markers that open a CHECK-ONLY section."""
CHECK_MARKERS: frozenset[str] = frozenset({"posixCheck", "windowsCheck"})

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

"""The keys a section can declare."""
_KEY = re.compile(r"NUCLEUS_[A-Z0-9_]+")


@dataclass(frozen=True, slots=True)
class Versions:
    """The parsed env file: its path, every pin, and each section's keys in order."""

    path: Path
    values: Mapping[str, str]
    sections: Mapping[str, tuple[str, ...]]

    def required(self, key: str) -> str:
        """Return the non-empty value of ``key``, or abandon the run naming the file."""
        value = self.values.get(key)
        if value is None or not value:
            raise BootstrapError(f"{key} missing in {self.path}")
        return value

    def tool_version(self, tool: str) -> str:
        """Return the declared version of ``tool``."""
        key = f"NUCLEUS_{tool.replace('-', '_').upper()}_VERSION"
        return self.required(key)

    def keys(self, section: str) -> tuple[str, ...]:
        """Return the keys ``section`` declares, in file order."""
        return self.sections[section]


def load(path: Path) -> Versions:
    """Parse the env file at ``path``, or abandon the run when it is absent."""
    if not path.is_file():
        raise BootstrapError(f"expected bootstrap versions file at {path}")
    values: dict[str, str] = {}
    sections: dict[str, list[str]] = {name: [] for name in MARKERS}
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        marker = _marker_for(line)
        if marker is not None:
            current = marker
            continue
        if line.startswith("# ---"):
            current = None
            continue
        key, separator, value = line.partition("=")
        if not separator or _KEY.fullmatch(key) is None:
            continue
        values[key] = value
        if current is not None:
            sections[current].append(key)
    frozen = {name: tuple(keys) for name, keys in sections.items()}
    return Versions(
        path=path,
        values=MappingProxyType(values),
        sections=MappingProxyType(frozen),
    )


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


def _marker_for(line: str) -> str | None:
    """Return the section name ``line`` opens, or ``None`` when it opens none."""
    for name, marker in MARKERS.items():
        if line == marker:
            return name
    return None

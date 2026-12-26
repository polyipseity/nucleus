"""Temporary bridge from command specs to the legacy global flag table.

Tasks 5 and 6 replace this bridge with real command-owned ``CommandSpec``
declarations. Until then the table is derived from the completion JSON through
``nucleus.core.cli_schema.load_legacy_specs`` so existing consumers keep working
without a second handwritten table. No new code should depend on this bridge.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from nucleus.core.cli_schema import LEGACY_SPEC_PATH, load_legacy_specs

"""Public API of this module."""
__all__ = (
    "COMMAND_FLAGS",
    "COMMAND_SUMMARIES",
    "FLAGS",
    "Flag",
)


@dataclass(frozen=True, slots=True)
class Flag:
    """One global flag: both names, whether it consumes a value, and its help text."""

    long: str
    short: str | None
    takes_value: bool
    description: str
    choices: tuple[str, ...] = ()


def _derive() -> tuple[
    tuple[Flag, ...],
    Mapping[str, frozenset[str]],
    Mapping[str, str],
]:
    """Derive the flag table, command flag sets, and summaries from the bridge specs."""
    flag_map: dict[str, Flag] = {}
    command_flags: dict[str, frozenset[str]] = {}
    command_summaries: dict[str, str] = {}
    for spec in load_legacy_specs(LEGACY_SPEC_PATH):
        keys: set[str] = set()
        for option in spec.options:
            key = option.long.removeprefix("--")
            keys.add(key)
            if key not in flag_map:
                flag_map[key] = Flag(
                    long=option.long,
                    short=option.short,
                    takes_value=option.takes_value,
                    description=option.help,
                    choices=option.choices,
                )
        command_flags[spec.name] = frozenset(keys)
        command_summaries[spec.name] = spec.summary
    ordered = tuple(flag_map[key] for key in sorted(flag_map))
    return ordered, command_flags, command_summaries


"""The derived ordered flags, command flag sets, and command summaries."""
_DERIVED_FLAGS, _COMMAND_FLAGS, _COMMAND_SUMMARIES = _derive()

"""Every flag the specs name, keyed by its long name without the leading dashes."""
FLAGS: Mapping[str, Flag] = MappingProxyType(
    {flag.long.removeprefix("--"): flag for flag in _DERIVED_FLAGS}
)

"""The commands and the flags each honours, keyed by command name."""
COMMAND_FLAGS: Mapping[str, frozenset[str]] = MappingProxyType(_COMMAND_FLAGS)

"""One-line summaries of the public commands, as ``--help`` prints them."""
COMMAND_SUMMARIES: Mapping[str, str] = MappingProxyType(_COMMAND_SUMMARIES)

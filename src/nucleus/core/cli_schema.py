"""Deterministic ``CommandSpec`` serialization for completion generation.

This module owns the JSON shape consumed by ``nucleus_check.completions``.
"""

from collections.abc import Mapping, Sequence
from typing import cast

from nucleus.core import jsonio
from nucleus.core.cli import ROOT_OPTIONS, CommandSpec, Option, Positional, Subcommand
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "completion_document",
    "completion_text",
)

"""The schema reference every completion document carries."""
_SPEC_SCHEMA = "./nucleus-cli-spec.schema.json"

"""The option long-name prefix for negating options."""
_NO_PREFIX = "--no-"

"""The option long-name prefix."""
_LONG_PREFIX = "--"

"""The schema valueType values a flag may carry."""
_VALUE_TYPES = ("path", "bytes", "enum", "count", "string")

"""The schema valueSource providers a flag or positional may reference."""
_VALUE_SOURCES = (
    "profiles",
    "sections",
    "replicas",
    "vm-ids",
    "log-names",
    "services",
    "config-keys",
    "verdicts",
    "endpoints",
    "steps",
)

"""The host platforms a flag may declare."""
_PLATFORMS = ("posix", "windows")


def completion_document(specs: Sequence[CommandSpec]) -> dict[str, JSON]:
    """Return the sorted-key completion document for ``specs``.

    Specs that share a command name are merged into one platform-scoped app:
    flags present on every copy drop their ``platforms`` field, while a flag
    declared by only one platform keeps its declared platform list.
    """
    by_name: dict[str, dict[str, JSON]] = {}
    order: list[str] = []
    for spec in specs:
        node = _app_node(spec)
        existing = by_name.get(spec.name)
        if existing is None:
            by_name[spec.name] = node
            order.append(spec.name)
        else:
            by_name[spec.name] = _merge_app(existing, node)
    apps: list[JSON] = [by_name[name] for name in order]
    root_flags: list[JSON] = [_flag_node(option) for option in ROOT_OPTIONS]
    return {"$schema": _SPEC_SCHEMA, "apps": apps, "rootFlags": root_flags}


def completion_text(specs: Sequence[CommandSpec]) -> str:
    """Return the deterministic JSON text for ``specs``."""
    return jsonio.dumps(completion_document(specs))


def _app_node(spec: CommandSpec) -> dict[str, JSON]:
    """Return one app object from ``spec``."""
    flags: list[JSON] = []
    for option in spec.options:
        if not option.hidden:
            flags.append(_flag_node(option))
    subcommands: list[JSON] = []
    for subcommand in spec.subcommands:
        if not subcommand.hidden:
            subcommands.append(_subcommand_node(subcommand))
    return {
        "globalFlags": flags,
        "name": spec.name,
        "subcommands": subcommands,
        "summary": spec.summary,
    }


def _subcommand_node(subcommand: Subcommand) -> JSON:
    """Return one subcommand object, omitting an empty nested command list."""
    flags: list[JSON] = []
    for option in subcommand.options:
        if not option.hidden:
            flags.append(_flag_node(option))
    positionals: list[JSON] = []
    for positional in subcommand.positionals:
        if not positional.hidden:
            positionals.append(_positional_node(positional))
    node: dict[str, JSON] = {
        "flags": flags,
        "name": subcommand.name,
        "positionals": positionals,
    }
    if subcommand.summary:
        node["description"] = subcommand.summary
    nested: list[JSON] = []
    for child in subcommand.subcommands:
        if not child.hidden:
            nested.append(_subcommand_node(child))
    if nested:
        node["subcommands"] = nested
    return node


def _merge_app(
    first: Mapping[str, JSON], second: Mapping[str, JSON]
) -> dict[str, JSON]:
    """Merge two serialized apps with the same command name."""
    merged = dict(first)
    merged["globalFlags"] = _merge_flags(
        first.get("globalFlags"), second.get("globalFlags")
    )
    merged["subcommands"] = _merge_subcommands(
        first.get("subcommands"), second.get("subcommands")
    )
    return merged


def _node_objects(value: JSON) -> list[Mapping[str, JSON]]:
    """Return the mapping entries of a serialized node array."""
    if not isinstance(value, list):
        return []
    objects: list[Mapping[str, JSON]] = []
    for item in value:
        if isinstance(item, Mapping):
            # WHY: narrowing the recursive `JSON` alias drops the mapping's
            # key and value types, so restore what ``isinstance`` proved.
            objects.append(cast("Mapping[str, JSON]", item))
    return objects


def _merge_flags(first: JSON, second: JSON) -> list[JSON]:
    """Merge flag arrays by long name, preserving first-seen order."""
    result: list[dict[str, JSON]] = [dict(flag) for flag in _node_objects(first)]
    by_long: dict[str, int] = {}
    for index, flag in enumerate(result):
        long = flag.get("long")
        if isinstance(long, str) and long:
            by_long[long] = index
    for flag in _node_objects(second):
        long = flag.get("long")
        if isinstance(long, str) and long in by_long:
            index = by_long[long]
            result[index] = _merge_flag(result[index], flag)
        else:
            result.append(dict(flag))
            if isinstance(long, str) and long:
                by_long[long] = len(result) - 1
    return list(result)


def _merge_flag(
    first: Mapping[str, JSON], second: Mapping[str, JSON]
) -> dict[str, JSON]:
    """Merge two declarations of one flag, combining platform scope."""
    result = dict(first)
    for key, value in second.items():
        if key != "platforms" and key not in result:
            result[key] = value
    platforms = _merged_platforms(first, second)
    if platforms is None:
        result.pop("platforms", None)
    else:
        result["platforms"] = list(platforms)
    return result


def _flag_platforms(flag: Mapping[str, JSON]) -> tuple[str, ...] | None:
    """Return one serialized flag's platform declaration, or ``None`` for all."""
    raw = flag.get("platforms")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise TypeError("flag 'platforms' must be a list of strings")
    values = tuple(item for item in raw if isinstance(item, str) and item in _PLATFORMS)
    if len(values) != len(raw):
        raise TypeError("flag 'platforms' contains an unknown platform")
    return values


def _merged_platforms(
    first: Mapping[str, JSON], second: Mapping[str, JSON]
) -> tuple[str, ...] | None:
    """Return the combined platforms of two copies of one flag."""
    left = _flag_platforms(first)
    right = _flag_platforms(second)
    if left is None or right is None:
        return None
    combined = set(left) | set(right)
    if set(_PLATFORMS) <= combined:
        return None
    return tuple(platform for platform in _PLATFORMS if platform in combined)


def _merge_subcommands(first: JSON, second: JSON) -> list[JSON]:
    """Merge subcommand arrays by name, preserving first-seen order."""
    result: list[dict[str, JSON]] = [dict(sub) for sub in _node_objects(first)]
    by_name: dict[str, int] = {}
    for index, sub in enumerate(result):
        name = sub.get("name")
        if isinstance(name, str) and name:
            by_name[name] = index
    for sub in _node_objects(second):
        name = sub.get("name")
        if isinstance(name, str) and name in by_name:
            index = by_name[name]
            result[index] = _merge_subcommand(result[index], sub)
        else:
            result.append(dict(sub))
            if isinstance(name, str) and name:
                by_name[name] = len(result) - 1
    return list(result)


def _merge_subcommand(
    first: Mapping[str, JSON], second: Mapping[str, JSON]
) -> dict[str, JSON]:
    """Merge two serialized declarations of one subcommand."""
    result = dict(first)
    result["flags"] = _merge_flags(first.get("flags"), second.get("flags"))
    result["positionals"] = _merge_positionals(
        first.get("positionals"), second.get("positionals")
    )
    if "subcommands" in first or "subcommands" in second:
        result["subcommands"] = _merge_subcommands(
            first.get("subcommands"), second.get("subcommands")
        )
    if "description" not in result and "description" in second:
        result["description"] = second["description"]
    return result


def _merge_positionals(first: JSON, second: JSON) -> list[JSON]:
    """Merge positional arrays by name, preserving first-seen order."""
    result: list[dict[str, JSON]] = [dict(item) for item in _node_objects(first)]
    by_name: dict[str, int] = {}
    for index, item in enumerate(result):
        name = item.get("name")
        if isinstance(name, str) and name:
            by_name[name] = index
    for item in _node_objects(second):
        name = item.get("name")
        if isinstance(name, str) and name in by_name:
            index = by_name[name]
            for key, value in item.items():
                result[index].setdefault(key, value)
        else:
            result.append(dict(item))
            if isinstance(name, str) and name:
                by_name[name] = len(result) - 1
    return list(result)


def _flag_node(option: Option) -> JSON:
    """Return one flag object, preserving the schema's optional fields."""
    node: dict[str, JSON] = {
        "long": option.long,
        "takesValue": option.takes_value,
    }
    if option.repeatable:
        node["repeatable"] = True
    if option.short is not None:
        node["short"] = option.short
    if option.help:
        node["description"] = option.help
    if option.choices:
        node["choices"] = list(option.choices)
    if option.takes_value:
        node["valueType"] = (
            option.value_type if option.value_type is not None else "string"
        )
    if option.value_source is not None:
        node["valueSource"] = option.value_source
    if option.platforms is not None:
        node["platforms"] = list(option.platforms)
    return node


def _positional_node(positional: Positional) -> JSON:
    """Return one positional object."""
    node: dict[str, JSON] = {
        "name": positional.name,
        "required": positional.required,
        "variadic": positional.variadic,
    }
    if positional.help:
        node["description"] = positional.help
    if positional.choices:
        node["choices"] = list(positional.choices)
    if positional.value_source is not None:
        node["valueSource"] = positional.value_source
    return node

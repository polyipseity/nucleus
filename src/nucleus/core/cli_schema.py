"""Deterministic ``CommandSpec`` serialization for completion generation.

This module owns the JSON shape consumed by ``nucleus_check.completions`` and
the temporary loader that materializes ``CommandSpec`` objects from the legacy
completion JSON. Tasks 5 and 6 replace that loader with command-owned specs.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Never, cast

from nucleus.core import jsonio
from nucleus.core.cli import CommandSpec, EntryPoint, Option, Positional, Subcommand
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = (
    "LEGACY_SPEC_PATH",
    "completion_document",
    "completion_text",
    "load_legacy_specs",
)

"""The committed legacy completion JSON path used until Tasks 5 and 6 land."""
LEGACY_SPEC_PATH = (
    Path(__file__).resolve().parents[2]
    / "nucleus_check"
    / "completions"
    / "nucleus-cli-spec.json"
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
    return {"$schema": _SPEC_SCHEMA, "apps": apps}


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


def _object(value: JSON, source: Path, context: str) -> Mapping[str, JSON]:
    """Return ``value`` narrowed to a string-keyed JSON mapping."""
    if not isinstance(value, Mapping):
        raise TypeError(f"{source}: {context} must be an object")
    # WHY: narrowing the recursive `JSON` alias drops the key and value types
    # of its `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", value)


def _invalid_field(source: Path, where: str, detail: str) -> Never:
    """Raise a schema-field error naming its source and location."""
    raise ValueError(f"{source}: {where}: field {detail}")


def _required_value(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> JSON:
    """Return a required field value or raise naming its source and location."""
    if key not in node or node[key] is None:
        raise ValueError(f"{source}: {where}: missing required field '{key}'")
    return node[key]


def _required_text(node: Mapping[str, JSON], key: str, source: Path, where: str) -> str:
    """Return a required string field or raise naming source and field."""
    raw = _required_value(node, key, source, where)
    if not isinstance(raw, str):
        _invalid_field(source, where, f"'{key}' must be a string")
    return raw


def _required_bool(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> bool:
    """Return a required boolean field or raise naming source and field."""
    raw = _required_value(node, key, source, where)
    if not isinstance(raw, bool):
        _invalid_field(source, where, f"'{key}' must be a boolean")
    return raw


def _required_list(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> list[JSON]:
    """Return a required array field or raise naming source and field."""
    raw = _required_value(node, key, source, where)
    if not isinstance(raw, list):
        _invalid_field(source, where, f"'{key}' must be a list")
    # WHY: narrowing the recursive `JSON` alias drops the item type of its
    # `Sequence` member, so restore what `isinstance` just proved.
    return cast("list[JSON]", raw)


def _optional_list(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> list[JSON] | None:
    """Return an optional array field, or ``None`` when absent."""
    raw = node.get(key)
    if raw is None:
        return None
    if not isinstance(raw, list):
        _invalid_field(source, where, f"'{key}' must be a list")
    # WHY: narrowing the recursive `JSON` alias drops the item type of its
    # `Sequence` member, so restore what `isinstance` just proved.
    return cast("list[JSON]", raw)


def _optional_text(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> str | None:
    """Return an optional string field, treating null as absent."""
    raw = node.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str):
        _invalid_field(source, where, f"'{key}' must be a string")
    return raw


def _optional_nonempty_text(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> str | None:
    """Return an optional non-empty string field, or ``None`` when absent."""
    raw = _optional_text(node, key, source, where)
    if raw == "":
        raise ValueError(f"{source}: {where}: field '{key}' must be non-empty")
    return raw


def _describe(node: Mapping[str, JSON], key: str, source: Path, where: str) -> str:
    """Return an optional description field, empty when absent."""
    raw = _optional_text(node, key, source, where)
    return "" if raw is None else raw


def _optional_bool(
    node: Mapping[str, JSON],
    key: str,
    source: Path,
    where: str,
    *,
    default: bool = False,
) -> bool:
    """Return an optional boolean field or its declared schema default."""
    raw = node.get(key)
    if raw is None:
        return default
    if not isinstance(raw, bool):
        _invalid_field(source, where, f"'{key}' must be a boolean")
    return raw


def _optional_string_tuple(
    node: Mapping[str, JSON], key: str, source: Path, where: str
) -> tuple[str, ...]:
    """Return an optional string-array field, empty when absent."""
    raw = node.get(key)
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _invalid_field(source, where, f"'{key}' must be a list")
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            _invalid_field(source, where, f"'{key}' must contain strings")
        values.append(item)
    return tuple(values)


def _optional_platforms(
    node: Mapping[str, JSON], source: Path, where: str
) -> tuple[str, ...] | None:
    """Return an optional platforms array, validating each declared platform."""
    raw = node.get("platforms")
    if raw is None:
        return None
    if not isinstance(raw, list):
        _invalid_field(source, where, "'platforms' must be a list")
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            _invalid_field(source, where, "'platforms' must contain strings")
        if item not in _PLATFORMS:
            _invalid_field(source, where, f"'platforms' value {item!r} is not allowed")
        values.append(item)
    return tuple(values)


def _dest(long: str) -> tuple[str, str | None]:
    """Return an option destination key and its negated destination when negating."""
    name = long.removeprefix(_LONG_PREFIX)
    if name.startswith("no-"):
        stripped = name.removeprefix("no-")
        return stripped.replace("-", "_"), stripped.replace("-", "_")
    return name.replace("-", "_"), None


def _options(raw: list[JSON], source: Path, where: str) -> tuple[Option, ...]:
    """Materialize a required flag array from legacy JSON."""
    options: list[Option] = []
    for item in raw:
        flag = _object(item, source, "every flag")
        long = _required_text(flag, "long", source, "flag")
        if not long:
            raise ValueError(f"{source}: every flag needs a non-empty 'long'")
        flag_where = f"{where}: flag '{long}'"
        takes_value = _required_bool(flag, "takesValue", source, flag_where)
        value_type = _optional_nonempty_text(flag, "valueType", source, flag_where)
        if takes_value and value_type is None:
            raise ValueError(
                f"{source}: {flag_where}: missing required field 'valueType'"
            )
        if value_type is not None and value_type not in _VALUE_TYPES:
            _invalid_field(
                source,
                flag_where,
                f"'valueType' value {value_type!r} is not allowed",
            )
        value_source = _optional_nonempty_text(flag, "valueSource", source, flag_where)
        if value_source is not None and value_source not in _VALUE_SOURCES:
            _invalid_field(
                source,
                flag_where,
                f"'valueSource' value {value_source!r} is not allowed",
            )
        dest, negates = _dest(long)
        options.append(
            Option(
                long=long,
                short=_optional_nonempty_text(flag, "short", source, flag_where),
                dest=dest,
                takes_value=takes_value,
                choices=_optional_string_tuple(flag, "choices", source, flag_where),
                negates=negates,
                help=_describe(flag, "description", source, flag_where),
                value_type=value_type,
                value_source=value_source,
                platforms=_optional_platforms(flag, source, flag_where),
            )
        )
    return tuple(options)


def _positionals(raw: list[JSON], source: Path, where: str) -> tuple[Positional, ...]:
    """Materialize a required positional array from legacy JSON."""
    positionals: list[Positional] = []
    for item in raw:
        entry = _object(item, source, "every positional")
        name = _required_text(entry, "name", source, "positional")
        if not name:
            raise ValueError(f"{source}: every positional needs a non-empty 'name'")
        pos_where = f"{where}: positional '{name}'"
        value_source = _optional_nonempty_text(entry, "valueSource", source, pos_where)
        if value_source is not None and value_source not in _VALUE_SOURCES:
            _invalid_field(
                source,
                pos_where,
                f"'valueSource' value {value_source!r} is not allowed",
            )
        positionals.append(
            Positional(
                name=name,
                help=_describe(entry, "description", source, pos_where),
                required=_optional_bool(entry, "required", source, pos_where),
                variadic=_optional_bool(entry, "variadic", source, pos_where),
                choices=_optional_string_tuple(entry, "choices", source, pos_where),
                value_source=value_source,
            )
        )
    return tuple(positionals)


def _subcommands(
    raw: list[JSON] | None, source: Path, prefix: str, where: str
) -> tuple[Subcommand, ...]:
    """Materialize a subcommand array from legacy JSON."""
    if raw is None:
        return ()
    subcommands: list[Subcommand] = []
    for item in raw:
        entry = _object(item, source, "every subcommand")
        name = _required_text(entry, "name", source, "subcommand")
        if not name:
            raise ValueError(f"{source}: every subcommand needs a non-empty 'name'")
        handler: EntryPoint = f"{prefix}:{name}"
        sub_where = f"{where}: subcommand '{name}'"
        flag_nodes = _required_list(entry, "flags", source, sub_where)
        positional_nodes = _required_list(entry, "positionals", source, sub_where)
        nested_nodes = _optional_list(entry, "subcommands", source, sub_where)
        subcommands.append(
            Subcommand(
                name=name,
                summary=_describe(entry, "description", source, sub_where),
                handler=handler,
                options=_options(flag_nodes, source, sub_where),
                subcommands=_subcommands(nested_nodes, source, handler, sub_where),
                positionals=_positionals(positional_nodes, source, sub_where),
            )
        )
    return tuple(subcommands)


def _command_spec(app: JSON, source: Path) -> CommandSpec:
    """Materialize one app object as a ``CommandSpec``."""
    entry = _object(app, source, "every app")
    name = _required_text(entry, "name", source, "every app")
    if not name:
        raise ValueError(f"{source}: every app needs a non-empty 'name'")
    app_where = f"app '{name}'"
    summary = _required_text(entry, "summary", source, app_where)
    description = _describe(entry, "description", source, app_where)
    if not description:
        description = summary
    return CommandSpec(
        name=name,
        summary=summary,
        description=description,
        options=_options(
            _required_list(entry, "globalFlags", source, app_where),
            source,
            app_where,
        ),
        subcommands=_subcommands(
            _required_list(entry, "subcommands", source, app_where),
            source,
            name,
            app_where,
        ),
    )


def load_legacy_specs(source: Path) -> tuple[CommandSpec, ...]:
    """Temporary loader: materialize ``CommandSpec`` objects from legacy JSON.

    This bridge exists only until Tasks 5 and 6 move every command to
    command-owned ``CommandSpec`` declarations.
    """
    if not source.is_file():
        raise ValueError(f"nucleus CLI spec not found: {source}")
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise OSError(f"cannot read nucleus CLI spec {source}: {exc}") from exc
    raw = jsonio.loads(text, source=str(source))
    if not isinstance(raw, Mapping):
        raise TypeError(f"{source}: expected a JSON object")
    # WHY: narrowing the recursive `JSON` alias drops the key and value types
    # of its `Mapping` member, so restore what `isinstance` just proved.
    root = cast("Mapping[str, JSON]", raw)
    apps = root.get("apps")
    if not isinstance(apps, list):
        raise TypeError(f"{source}: 'apps' must be a list")
    if not apps:
        raise ValueError(f"{source}: 'apps' must be a non-empty list")
    seen: set[str] = set()
    for item in apps:
        entry = _object(item, source, "every app")
        name = entry.get("name")
        if not isinstance(name, str):
            raise TypeError(f"{source}: every app needs a string 'name'")
        if not name:
            raise ValueError(f"{source}: every app needs a non-empty 'name'")
        if name in seen:
            raise ValueError(f"{source}: duplicate app name '{name}'")
        seen.add(name)
    schema = root.get("$schema")
    if not isinstance(schema, str):
        if schema is None:
            raise ValueError(f"{source}: missing required field '$schema'")
        _invalid_field(source, "$schema", "'$schema' must be a string")
    return tuple(_command_spec(item, source) for item in apps)

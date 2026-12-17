"""Load and validate DSC v3 configuration documents.

A ``*.dsc.yml`` document is read with the tree's YAML reader and checked
against the v3 shape: ``$schema`` and ``resources`` at the root, and each
resource carrying a ``name`` and a ``type``, with an optional ``properties``
mapping. Nested ``properties.resources`` lists are validated recursively, and
resource names must be unique across the whole document. Any v0.2 key is
rejected with a hard error naming the file and the line.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

import yaml

from nucleus.core import fs, yamlio
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("DocumentError", "DscDocument", "DscResource", "load")

"""The v0.2 keys that must not appear at the document root."""
_ROOT_V0_2_KEYS: frozenset[str] = frozenset(
    {"configurationVersion", "directives", "id", "properties", "resource", "settings"}
)

"""The v0.2 keys that must not appear in a resource mapping."""
_RESOURCE_V0_2_KEYS: frozenset[str] = frozenset(
    {"configurationVersion", "directives", "id", "resource", "settings"}
)

"""The resource keys represented by explicit fields on ``DscResource``."""
_RESOURCE_KEYS: frozenset[str] = frozenset(
    {"dependsOn", "metadata", "name", "properties", "type"}
)

"""The root keys represented by explicit fields on ``DscDocument``."""
_ROOT_KEYS: frozenset[str] = frozenset({"$schema", "resources"})

"""The v3 spelling each rejected v0.2 key points at."""
_V0_2_HINTS: Mapping[str, str] = MappingProxyType(
    {
        "configurationVersion": "drop it",
        "directives": "put the description in 'metadata.description'",
        "id": "use 'name'",
        "resource": "use 'type'",
        "settings": "use 'properties'",
    }
)

"""The immutable empty mapping shared by absent optional fields."""
_EMPTY_MAPPING: Mapping[str, JSON] = MappingProxyType({})


class DocumentError(ValueError):
    """A DSC document is unreadable or does not have the v3 shape."""


@dataclass(frozen=True, slots=True)
class DscResource:
    """One resource instance declared by a DSC v3 document."""

    name: str
    """The resource name, unique across the document and its nested lists."""

    type: str
    """The resource type, such as ``Microsoft.WinGet/Package``."""

    properties: Mapping[str, JSON]
    """The resource's declared properties, empty when omitted."""

    metadata: Mapping[str, JSON]
    """The resource's optional metadata, empty when omitted."""

    depends_on: tuple[str, ...]
    """The resource's ``dependsOn`` entries, in file order."""

    extra: Mapping[str, JSON]
    """Resource keys outside the modeled fields, preserved verbatim."""


@dataclass(frozen=True, slots=True)
class DscDocument:
    """A validated DSC v3 configuration document."""

    schema: str
    """The ``$schema`` URI the document declares."""

    resources: tuple[DscResource, ...]
    """The resources declared by the document, in file order."""

    extra: Mapping[str, JSON]
    """Root keys outside the modeled fields, such as ``metadata`` or ``parameters``."""


def load(path: Path) -> DscDocument:
    """Parse ``path`` as a DSC v3 document and return its validated shape.

    Raises:
        DocumentError: When the YAML is malformed, a v0.2 key is present, a
            required v3 field is missing or has the wrong shape, or a resource
            name repeats. The message names the file and the line.
    """
    text = fs.read_text(path)
    locations = _compose(text, path)
    value = _parse_yaml(text, path, locations)
    if not isinstance(value, Mapping):
        raise DocumentError(
            f"{path}:{locations.node()}: document root must be a mapping"
        )
    root = cast("Mapping[str, JSON]", value)
    _reject_v0_2(root, path, locations, (), _ROOT_V0_2_KEYS)
    schema = _required_string(root, "$schema", path, locations, ())
    resources_value = _required(root, "resources", path, locations, ())
    seen: dict[str, tuple[str | int, ...]] = {}
    resources = _resources(resources_value, path, locations, ("resources",), seen)
    return DscDocument(
        schema=schema,
        resources=resources,
        extra=_extra(root, _ROOT_KEYS),
    )


@dataclass(frozen=True, slots=True)
class _Locations:
    """The one-based line of each key and node in a composed YAML tree."""

    keys: Mapping[tuple[str | int, ...], int]
    nodes: Mapping[tuple[str | int, ...], int]

    @classmethod
    def from_node(cls, node: yaml.Node | None) -> _Locations:
        """Collect the line of every key and node under ``node``."""
        keys: dict[tuple[str | int, ...], int] = {}
        nodes: dict[tuple[str | int, ...], int] = {}
        if node is None:
            nodes[()] = 1
        else:
            _collect_locations(node, (), keys, nodes)
        return cls(
            keys=MappingProxyType(keys),
            nodes=MappingProxyType(nodes),
        )

    def key(self, *path: str | int) -> int:
        """Return the line where the key at ``path`` starts."""
        return self.keys[path]

    def node(self, *path: str | int) -> int:
        """Return the line where the node at ``path`` starts."""
        return self.nodes[path]


def _compose(text: str, path: Path) -> _Locations:
    """Compose ``text`` for line lookups, naming ``path`` and line on syntax errors."""
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as error:
        line = _error_line(error)
        raise DocumentError(f"{path}:{line}: invalid YAML: {error}") from error
    return _Locations.from_node(node)


def _parse_yaml(text: str, path: Path, locations: _Locations) -> JSON:
    """Parse ``text`` with the tree's YAML reader, naming ``path`` and line on failure."""
    try:
        return yamlio.loads(text)
    except yaml.YAMLError as error:
        line = _error_line(error)
        raise DocumentError(f"{path}:{line}: invalid YAML: {error}") from error
    except (TypeError, ValueError) as error:
        line = _shape_error_line(error, locations)
        raise DocumentError(f"{path}:{line}: invalid YAML: {error}") from error


def _error_line(error: yaml.YAMLError) -> int:
    """Return the one-based line a PyYAML error points at, or 1 when it has none."""
    mark = getattr(error, "problem_mark", None)
    if isinstance(mark, yaml.Mark):
        return mark.line + 1
    return 1


def _shape_error_line(error: TypeError | ValueError, locations: _Locations) -> int:
    """Return the line of the node a ``yamlio`` shape error names."""
    message = str(error)
    for suffix in (": mapping key is not a string", ": not a JSON-shaped node"):
        if not message.endswith(suffix):
            continue
        prefix = message[: -len(suffix)]
        path = tuple(prefix.split(": ")) if prefix else ()
        if path in locations.keys:
            return locations.keys[path]
        if path in locations.nodes:
            return locations.nodes[path]
        break
    return 1


def _collect_locations(
    node: yaml.Node,
    path: tuple[str | int, ...],
    keys: dict[tuple[str | int, ...], int],
    nodes: dict[tuple[str | int, ...], int],
) -> None:
    """Record ``node``'s start line and descend through mappings and sequences."""
    nodes[path] = _line(node)
    if isinstance(node, yaml.MappingNode):
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode):
                child = (*path, str(key_node.value))
                keys[child] = _line(key_node)
                _collect_locations(value_node, child, keys, nodes)
    elif isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            _collect_locations(item, (*path, index), keys, nodes)


def _line(node: yaml.Node) -> int:
    """Return the one-based line where ``node`` starts."""
    return cast("int", node.start_mark.line) + 1


def _path_text(node_path: tuple[str | int, ...]) -> str:
    """Render a YAML path such as ``resources[0].properties.resources[1]``."""
    text = ""
    for segment in node_path:
        if isinstance(segment, int):
            text = f"{text}[{segment}]"
        elif text:
            text = f"{text}.{segment}"
        else:
            text = segment
    return text


def _where(node_path: tuple[str | int, ...]) -> str:
    """Return the error prefix naming ``node_path``, empty at the document root."""
    return f"{_path_text(node_path)}: " if node_path else ""


def _reject_v0_2(
    mapping: Mapping[str, JSON],
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
    rejected: frozenset[str],
) -> None:
    """Raise naming the first v0.2 key present in ``mapping``."""
    where = _where(node_path)
    for key in mapping:
        if key not in rejected:
            continue
        line = locations.key(*node_path, key)
        if key == "properties" and not node_path:
            raise DocumentError(
                f"{path}:{line}: v0.2 'properties' wrapper is not valid in a "
                "DSC v3 document; 'resources' belongs at the root"
            )
        hint = _V0_2_HINTS.get(key)
        detail = f"; {hint}" if bool(hint) else ""
        raise DocumentError(
            f"{path}:{line}: {where}v0.2 key '{key}' is not valid in a DSC v3 "
            f"document{detail}"
        )


def _required(
    mapping: Mapping[str, JSON],
    key: str,
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
) -> JSON:
    """Return ``mapping[key]`` or raise naming the missing field's container."""
    if key not in mapping:
        raise DocumentError(
            f"{path}:{locations.node(*node_path)}: {_where(node_path)}"
            f"missing required key '{key}'"
        )
    return mapping[key]


def _required_string(
    mapping: Mapping[str, JSON],
    key: str,
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
) -> str:
    """Return ``mapping[key]`` when it is a non-empty string, or raise."""
    value = _required(mapping, key, path, locations, node_path)
    if not isinstance(value, str) or not value:
        raise DocumentError(
            f"{path}:{locations.key(*node_path, key)}: {_where(node_path)}"
            f"'{key}' must be a non-empty string"
        )
    return value


def _resources(
    value: JSON,
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
    seen: dict[str, tuple[str | int, ...]],
) -> tuple[DscResource, ...]:
    """Validate a ``resources`` sequence recursively and return its instances."""
    if not isinstance(value, list):
        raise DocumentError(
            f"{path}:{locations.key(*node_path)}: {_where(node_path)}"
            "'resources' must be a sequence"
        )
    items = cast("list[JSON]", value)
    resources: list[DscResource] = []
    for index, item in enumerate(items):
        resource_path: tuple[str | int, ...] = (*node_path, index)
        where = _where(resource_path)
        if not isinstance(item, Mapping):
            raise DocumentError(
                f"{path}:{locations.node(*resource_path)}: {where}"
                "resource must be a mapping"
            )
        mapping = cast("Mapping[str, JSON]", item)
        _reject_v0_2(mapping, path, locations, resource_path, _RESOURCE_V0_2_KEYS)
        name = _required_string(mapping, "name", path, locations, resource_path)
        first = seen.get(name)
        if first is not None:
            raise DocumentError(
                f"{path}:{locations.key(*resource_path, 'name')}: {where}"
                f"duplicate resource name '{name}' "
                f"(first declared at {_path_text(first)})"
            )
        seen[name] = resource_path
        resource_type = _required_string(
            mapping, "type", path, locations, resource_path
        )
        properties = _properties(mapping, path, locations, resource_path)
        metadata = _metadata(mapping, path, locations, resource_path)
        depends_on = _depends_on(mapping, path, locations, resource_path)
        nested = properties.get("resources")
        if isinstance(nested, list):
            _resources(
                nested,
                path,
                locations,
                (*resource_path, "properties", "resources"),
                seen,
            )
        resources.append(
            DscResource(
                name=name,
                type=resource_type,
                properties=properties,
                metadata=metadata,
                depends_on=depends_on,
                extra=_extra(mapping, _RESOURCE_KEYS),
            )
        )
    return tuple(resources)


def _properties(
    mapping: Mapping[str, JSON],
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
) -> Mapping[str, JSON]:
    """Return the optional resource ``properties`` mapping, empty when absent."""
    if "properties" not in mapping:
        return _EMPTY_MAPPING
    value = mapping["properties"]
    if not isinstance(value, Mapping):
        raise DocumentError(
            f"{path}:{locations.key(*node_path, 'properties')}: "
            f"{_where(node_path)}resource 'properties' must be a mapping"
        )
    return cast("Mapping[str, JSON]", value)


def _metadata(
    mapping: Mapping[str, JSON],
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
) -> Mapping[str, JSON]:
    """Return the optional resource ``metadata`` mapping, empty when absent."""
    if "metadata" not in mapping:
        return _EMPTY_MAPPING
    value = mapping["metadata"]
    if not isinstance(value, Mapping):
        raise DocumentError(
            f"{path}:{locations.key(*node_path, 'metadata')}: "
            f"{_where(node_path)}resource 'metadata' must be a mapping"
        )
    return cast("Mapping[str, JSON]", value)


def _depends_on(
    mapping: Mapping[str, JSON],
    path: Path,
    locations: _Locations,
    node_path: tuple[str | int, ...],
) -> tuple[str, ...]:
    """Return the optional resource ``dependsOn`` strings, in file order."""
    if "dependsOn" not in mapping:
        return ()
    value = mapping["dependsOn"]
    if not isinstance(value, list):
        raise DocumentError(
            f"{path}:{locations.key(*node_path, 'dependsOn')}: "
            f"{_where(node_path)}resource 'dependsOn' must be a sequence"
        )
    dependencies: list[str] = []
    for index, entry in enumerate(cast("list[JSON]", value)):
        if not isinstance(entry, str):
            entry_path = (*node_path, "dependsOn", index)
            raise DocumentError(
                f"{path}:{locations.node(*entry_path)}: {_where(entry_path)}"
                "'dependsOn' entries must be strings"
            )
        dependencies.append(entry)
    return tuple(dependencies)


def _extra(mapping: Mapping[str, JSON], known: frozenset[str]) -> Mapping[str, JSON]:
    """Return every key of ``mapping`` not named by ``known``, preserved verbatim."""
    return MappingProxyType(
        {key: value for key, value in mapping.items() if key not in known}
    )

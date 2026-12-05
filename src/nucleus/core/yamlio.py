"""Deterministic YAML read and write on PyYAML's safe loader.

The same value always produces the same bytes: block style, sorted mapping
keys, and unescaped non-ASCII text. Loading accepts only the JSON vocabulary,
so a document never yields a value its consumers cannot hold.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml

from nucleus.core import fs
from nucleus.core.jsonio import JSON

"""Public API of this module."""
__all__ = ("dumps", "loads", "read", "write_atomic")


class _JSONSafeLoader(yaml.SafeLoader):
    """A safe loader that leaves a timestamp scalar as the text it is written as.

    The timestamp resolver is dropped, so ``date: 2026-01-01`` arrives as that
    string instead of a ``datetime.date``. The resolver table is rebuilt in this
    class body rather than delegated to so the parent loader keeps its own.
    """

    yaml_implicit_resolvers = {
        character: [
            (tag, pattern)
            for tag, pattern in resolvers
            if tag != "tag:yaml.org,2002:timestamp"
        ]
        for character, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


def loads(text: str) -> JSON:
    """Parse one YAML document into JSON-shaped data, ``None`` when the document is empty.

    A node outside the JSON vocabulary, such as a set or bytes, and a mapping key
    that is not text both raise ``ValueError`` naming the path of the first one.
    """
    parsed: JSON = yaml.load(text, Loader=_JSONSafeLoader)
    _require_json_shaped(parsed, "")
    return parsed


def read(path: Path) -> JSON:
    """Parse the YAML document at ``path``, ``None`` when the file is empty."""
    return loads(fs.read_text(path))


def dumps(value: JSON) -> str:
    """Serialize ``value`` as block-style YAML with sorted mapping keys."""
    return yaml.safe_dump(
        value,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=True,
    )


def write_atomic(path: Path, value: JSON) -> None:
    """Write ``value`` to ``path`` as deterministic YAML, atomically."""
    fs.write_text_atomic(path, dumps(value))


def _require_json_shaped(value: JSON, path: str) -> None:
    """Raise ``ValueError`` naming the first node outside the JSON vocabulary."""
    name = type(value).__name__
    if value is None or isinstance(value, (bool, int, float, str)):
        return
    if isinstance(value, dict):
        # WHY: narrowing the recursive `JSON` alias drops the type arguments of
        # its `Mapping` member, so restore them. A YAML key is any hashable, so
        # the key type is checked at runtime instead of trusted from the cast.
        mapping = cast("Mapping[str, JSON]", value)
        for key, item in mapping.items():
            if not isinstance(key, str):
                raise ValueError(
                    f"{_child(path, str(key))}: mapping key is not a string"
                )
            _require_json_shaped(item, _child(path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _require_json_shaped(item, _child(path, str(index)))
    else:
        raise ValueError(f"{_child(path, name)}: not a JSON-shaped node")


def _child(path: str, segment: str) -> str:
    """Return the path of the node ``segment`` inside the node at ``path``."""
    return segment if not path else f"{path}: {segment}"

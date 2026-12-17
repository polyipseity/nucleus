"""Deterministic JSON read and write.

Output is byte-stable: two-space indent, case-sensitive sorted keys, unescaped
non-ASCII text, compact empty containers, and exactly one trailing newline.
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import fs

"""Public API of this module."""
__all__ = ("JSON", "dumps", "loads", "read", "write_atomic")


type JSON = None | bool | int | float | str | Sequence[JSON] | Mapping[str, JSON]


def dumps(value: JSON) -> str:
    """Serialize ``value`` deterministically as JSON with one trailing newline.

    ``Mapping`` subclasses, including a read-only proxy, serialize as the same
    sorted object a plain ``dict`` does.
    """
    return (
        json.dumps(
            _plain(value),
            default=_encode_unsupported,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def loads(text: str, *, source: str = "<string>") -> JSON:
    """Parse ``text`` as JSON, raising ``ValueError`` naming ``source`` when malformed."""
    try:
        parsed: JSON = cast("JSON", json.loads(text))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{source}: invalid JSON: {exc}") from exc
    return parsed


def read(path: Path) -> JSON:
    """Parse the JSON document at ``path``."""
    return loads(fs.read_text(path), source=str(path))


def write_atomic(path: Path, value: JSON) -> None:
    """Write ``value`` to ``path`` as deterministic JSON, atomically."""
    fs.write_text_atomic(path, dumps(value))


def _plain(value: JSON) -> JSON:
    """Return ``value`` with every ``Mapping`` replaced by a plain ``dict``.

    ``json`` encodes only ``dict`` itself, so any other ``Mapping`` would reach
    the ``default=`` hook instead of being serialized as an object.
    """
    if isinstance(value, Mapping):
        # WHY: narrowing the recursive `JSON` alias drops the type arguments of
        # its `Mapping` member, so restore what `isinstance` just proved.
        mapping = cast("Mapping[str, JSON]", value)
        return {key: _plain(item) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _encode_unsupported(value: JSON) -> JSON:
    """Encode the values ``json`` refuses: a ``Path`` as its string, a set as a sorted list."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (set, frozenset)):
        return cast("JSON", sorted(value))
    raise TypeError(f"not JSON-serializable: {type(value).__name__}")

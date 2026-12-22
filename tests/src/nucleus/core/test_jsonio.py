"""Behavioural tests for `nucleus.core.jsonio`."""

import json
from pathlib import Path
from types import MappingProxyType
from typing import cast

import pytest

from nucleus.core import jsonio
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()


def test_dumps_is_byte_deterministic() -> None:
    """Key order, indentation, and empty containers have exactly one rendering."""
    value: JSON = cast("JSON", {"b": 1, "a": [], "c": {}, "d": [1, 2]})
    assert jsonio.dumps(value) == (
        '{\n  "a": [],\n  "b": 1,\n  "c": {},\n  "d": [\n    1,\n    2\n  ]\n}\n'
    )


def test_dumps_sorts_keys_case_sensitively() -> None:
    """Uppercase keys sort before lowercase ones, unlike a case-folded sort."""
    assert jsonio.dumps({"a": 1, "B": 2}) == '{\n  "B": 2,\n  "a": 1\n}\n'


def test_dumps_keeps_non_ascii_text_literal() -> None:
    """Non-ASCII text is written as UTF-8 rather than escaped."""
    assert jsonio.dumps("h\u00e9llo") == '"h\u00e9llo"\n'


def test_dumps_ends_with_exactly_one_newline() -> None:
    """The payload is newline-terminated once, not twice or not at all."""
    text = jsonio.dumps({"a": [1]})
    assert text.endswith("\n")
    assert not text.endswith("\n\n")


def test_dumps_serializes_sets_as_sorted_lists() -> None:
    """A set becomes a list in sorted order, so its bytes do not depend on hashing."""
    # WHY: sets sit outside the `JSON` type on purpose; `dumps` is what encodes them.
    value = cast(JSON, {"tags": {"c", "a", "b"}})
    assert (
        jsonio.dumps(value) == '{\n  "tags": [\n    "a",\n    "b",\n    "c"\n  ]\n}\n'
    )
    frozen = cast(JSON, {"tags": frozenset({"b", "a"})})
    assert jsonio.dumps(frozen) == '{\n  "tags": [\n    "a",\n    "b"\n  ]\n}\n'


def test_dumps_serializes_a_path_as_its_string(tmp_path: Path) -> None:
    """A `Path` is written as the literal path text, separators included."""
    # WHY: `Path` sits outside the `JSON` type on purpose; `dumps` is what encodes it.
    root = tmp_path / "nucleus"
    value = cast(JSON, {"root": root})
    assert jsonio.dumps(value) == json.dumps({"root": str(root)}, indent=2) + "\n"


def test_dumps_normalizes_a_mapping_to_a_dict() -> None:
    """A read-only mapping serializes as the plain dict holding the same items."""
    assert jsonio.dumps(MappingProxyType({"b": 1, "a": 2})) == jsonio.dumps(
        {"a": 2, "b": 1}
    )
    nested = MappingProxyType({"a": (MappingProxyType({"d": 4}),)})
    assert jsonio.dumps(nested) == jsonio.dumps({"a": ({"d": 4},)})


def test_dumps_rejects_a_value_json_cannot_encode() -> None:
    """An unsupported object raises instead of being written as a placeholder."""
    # WHY: bytes sit outside the `JSON` type on purpose; this proves the refusal path.
    raw = cast("object", b"raw")
    with pytest.raises(TypeError, match="bytes"):
        jsonio.dumps(cast("JSON", raw))


def test_loads_inverts_dumps() -> None:
    """Serializing and parsing again returns the original value."""
    value: JSON = {"name": "nucleus", "nested": [None, True, 1.5, "x"]}
    assert jsonio.loads(jsonio.dumps(value)) == value


def test_loads_reports_the_source_for_malformed_text() -> None:
    """The error names the document the caller pointed at."""
    with pytest.raises(ValueError, match="config.json: invalid JSON"):
        jsonio.loads("{", source="config.json")


def test_write_atomic_and_read_round_trip_through_a_file(tmp_path: Path) -> None:
    """The file writer and reader agree, and missing parents are created."""
    target = tmp_path / "nested" / "doc.json"
    value: JSON = {"a": [1, 2], "b": {"c": None}}
    jsonio.write_atomic(target, value)
    assert jsonio.read(target) == value


def test_read_names_the_path_for_malformed_text(tmp_path: Path) -> None:
    """A malformed file reports its own path as the source."""
    target = tmp_path / "doc.json"
    target.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="doc.json"):
        jsonio.read(target)

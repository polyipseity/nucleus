"""Behavioural tests for `nucleus.core.yamlio`."""

from pathlib import Path

import pytest

from nucleus.core import yamlio
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()


def test_dumps_uses_block_style_with_sorted_keys() -> None:
    """Mappings sort and sequences stay block-style rather than flow-style."""
    assert yamlio.dumps({"b": 1, "a": [1, 2]}) == "a:\n- 1\n- 2\nb: 1\n"


def test_dumps_is_independent_of_mapping_insertion_order() -> None:
    """The same value produces the same bytes however the mapping was built."""
    assert yamlio.dumps({"a": 1, "b": 2}) == yamlio.dumps({"b": 2, "a": 1})


def test_dumps_keeps_non_ascii_text_literal() -> None:
    """Non-ASCII text is written as UTF-8 rather than escaped."""
    assert yamlio.dumps({"name": "h\u00e9llo"}) == "name: h\u00e9llo\n"


def test_loads_returns_json_shaped_data() -> None:
    """Scalars, truth values, and nulls parse into the JSON vocabulary."""
    assert yamlio.loads("a: 1\nb:\n- true\n- null\n") == {"a": 1, "b": [True, None]}


def test_loads_returns_none_for_an_empty_document() -> None:
    """An empty document is a null document, not an error."""
    assert yamlio.loads("") is None


def test_loads_keeps_an_unquoted_date_as_text() -> None:
    """A timestamp-shaped scalar arrives as the string it is written as."""
    assert yamlio.loads("date: 2026-01-01\n") == {"date": "2026-01-01"}


def test_loads_rejects_a_node_outside_the_json_vocabulary() -> None:
    """A `!!set` is a Python set, and the error names the path of that node."""
    with pytest.raises(ValueError) as caught:
        yamlio.loads("services:\n  enabled: !!set\n    a: null\n")
    assert "set" in str(caught.value)
    assert "services: enabled" in str(caught.value)


def test_loads_rejects_a_non_string_top_level_key() -> None:
    """A numeric key cannot be held by `Mapping[str, JSON]` and is named by path."""
    with pytest.raises(ValueError) as caught:
        yamlio.loads("1: a\n")
    assert str(caught.value) == "1: mapping key is not a string"


def test_loads_rejects_a_non_string_nested_key() -> None:
    """A nested numeric key is rejected with the path of its parent."""
    with pytest.raises(ValueError) as caught:
        yamlio.loads("services:\n  2: a\n")
    assert str(caught.value) == "services: 2: mapping key is not a string"


def test_loads_keeps_string_keys_at_every_depth() -> None:
    """String keys stay accepted, including when nested."""
    assert yamlio.loads("a:\n  b: 1\n") == {"a": {"b": 1}}


def test_read_returns_none_for_an_empty_file(tmp_path: Path) -> None:
    """An empty file on disk behaves like an empty document."""
    target = tmp_path / "empty.yml"
    target.write_text("", encoding="utf-8")
    assert yamlio.read(target) is None


def test_write_atomic_and_read_round_trip_through_a_file(tmp_path: Path) -> None:
    """The file writer and reader agree, and missing parents are created."""
    target = tmp_path / "nested" / "doc.yml"
    value: JSON = {
        "name": "nucleus",
        "list": [1, True, None],
        "nested": {"key": "value"},
    }
    yamlio.write_atomic(target, value)
    assert yamlio.read(target) == value

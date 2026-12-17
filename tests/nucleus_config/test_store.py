"""Tests for the config document model: merge, paths, flattening, and rendering."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from nucleus.core.jsonio import JSON
from nucleus_config import console, defaults, store

"""Public API of this test module (empty)."""
__all__ = ()


def _mapping(value: JSON) -> Mapping[str, JSON]:
    """Return ``value`` as an object, failing the test when it is another shape."""
    assert isinstance(value, Mapping)
    return cast("Mapping[str, JSON]", value)


def test_merge_sorts_the_union_of_object_keys() -> None:
    """Two object levels print in sorted key order, as ``jq``'s deep merge did."""
    merged = _mapping(store.merge({"b": 1, "a": {"z": 1}}, {"a": {"y": 2}}))
    assert merged == {"a": {"y": 2, "z": 1}, "b": 1}
    assert list(merged) == ["a", "b"]
    assert list(_mapping(merged["a"])) == ["y", "z"]


def test_merge_keeps_a_new_subtree_in_file_order() -> None:
    """A subtree only the user file has is taken wholesale, unsorted."""
    merged = _mapping(store.merge({"a": 1}, {"b": {"z": 1, "y": 2}}))
    assert list(_mapping(merged["b"])) == ["z", "y"]


def test_merge_treats_null_as_unset() -> None:
    """A null override leaves the base value, so a default shows through again."""
    assert store.merge({"a": {"b": 3}}, {"a": {"b": None}}) == {"a": {"b": 3}}


def test_merge_replaces_an_array_wholesale() -> None:
    """Arrays replace instead of concatenating."""
    assert store.merge({"a": [1, 2, 3]}, {"a": [9]}) == {"a": [9]}


def test_merge_replaces_the_document_with_a_non_object_root() -> None:
    """A user file that is not an object becomes the whole document."""
    assert store.merge({"a": 1}, [1, 2]) == [1, 2]


def test_leaves_flatten_objects_and_stop_at_arrays() -> None:
    """Nested paths join with dots, arrays are leaves, and empty objects vanish."""
    assert list(store.leaves({"a": {"b": [1, 2]}, "c": {}, "d": None})) == [
        ("a.b", [1, 2]),
        ("d", None),
    ]


def test_leaves_treat_a_non_object_root_as_one_leaf() -> None:
    """An array at the root prints under the empty key, as ``flat("")`` did."""
    assert list(store.leaves([1])) == [("", [1])]


def test_value_at_empty_key_returns_the_document() -> None:
    """``jq``'s ``split(".")`` of "" is no segments, so the whole document shows."""
    assert store.value_at({"a": 1}, "") == {"a": 1}


def test_value_at_raises_for_a_missing_segment() -> None:
    """A missing key is a KeyError, which the caller maps to a silent status 1."""
    with pytest.raises(KeyError):
        store.value_at({"a": 1}, "b")


def test_value_at_raises_below_a_scalar() -> None:
    """A scalar cannot be indexed, so the walk fails instead of printing a default."""
    with pytest.raises(KeyError):
        store.value_at({"a": 1}, "a.b")


def test_pretty_compacts_empty_containers() -> None:
    """``jq`` prints an empty object and array on one line."""
    assert store.pretty({}) == "{}"
    assert store.pretty([]) == "[]"


def test_render_prints_a_string_unquoted_and_a_container_indented() -> None:
    """``jq -r`` output is raw for a string and JSON for a container."""
    assert store.render("yes") == "yes"
    assert store.render(True) == "true"
    assert store.render([1]) == "[\n  1\n]"


def test_set_stores_a_non_finite_constant_as_a_string(config_file: Path) -> None:
    """``jq``'s ``fromjson`` rejects NaN, so the value falls back to the raw word."""
    store.set_value("k", "NaN")
    assert json.loads(config_file.read_text(encoding="utf-8")) == {"k": "NaN"}


def test_set_writes_one_trailing_newline(config_file: Path) -> None:
    """The file stays newline-terminated, as the shell's jq output was."""
    store.set_value("k", "1")
    assert config_file.read_text(encoding="utf-8") == '{\n  "k": 1\n}\n'


def test_set_refuses_to_stack_below_an_indirection(config_file: Path) -> None:
    """A nested set below a second key keeps the earlier sibling intact."""
    store.set_value("a.b", "1")
    store.set_value("a.c", "2")
    assert json.loads(config_file.read_text(encoding="utf-8")) == {
        "a": {"b": 1, "c": 2}
    }


def test_defaults_rejects_a_declaration_that_is_not_an_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed declaration fails loudly instead of merging a non-object."""

    def _stray(_text: str, *, source: str) -> JSON:
        """Return a value the declaration must never hold."""
        del source
        return list[JSON]()

    monkeypatch.setattr(defaults.jsonio, "loads", _stray)
    with pytest.raises(console.ConfigError, match="TEXT is not a JSON object"):
        defaults.document()


def test_defaults_wraps_a_parse_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A declaration that stops parsing is the command's error, not a ``ValueError``."""

    def _broken(_text: str, *, source: str) -> JSON:
        """Fail the way ``jsonio.loads`` does for malformed text."""
        raise ValueError(f"{source}: invalid JSON: boom")

    monkeypatch.setattr(defaults.jsonio, "loads", _broken)
    with pytest.raises(console.ConfigError, match="invalid JSON: boom"):
        defaults.document()

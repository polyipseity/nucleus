"""The shared disk-space policy loader, schema validation, and path selection."""

import json
from pathlib import Path

import pytest

from nucleus.core import space
from tests.scripts_support import REPO_ROOT, capture, require_tool

"""Public API of this test module (empty)."""
__all__ = ()

"""The policy file beside the loader."""
_POLICY = REPO_ROOT / "src" / "nucleus" / "space-policy.json"

"""The schema beside the policy."""
_SCHEMA = REPO_ROOT / "src" / "nucleus" / "space-policy.schema.json"


def test_policy_defaults_are_16gb_and_64gb() -> None:
    """The committed policy carries the 16 GB floor and 64 GB ceiling."""
    policy = space.load()
    assert policy == space.Policy(
        min_free_bytes=16000000000, max_free_bytes=64000000000
    )
    assert space.minimum(policy) == 16000000000


def test_policy_validates_against_its_schema() -> None:
    """The repository schema checker accepts the committed policy."""
    checker = require_tool("check-jsonschema")
    completed = capture((checker, "--schemafile", str(_SCHEMA), str(_POLICY)))
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_schema_rejects_a_negative_or_missing_number(tmp_path: Path) -> None:
    """The schema requires both nonnegative integer fields."""
    checker = require_tool("check-jsonschema")
    for name, low, high in (
        ("negative", -1, 64000000000),
        ("missing", None, 64000000000),
        ("string", "16000000000", 64000000000),
        ("bool", True, 64000000000),
    ):
        document: dict[str, object] = {
            "$schema": "./space-policy.schema.json",
            "maxFreeBytes": high,
        }
        if low is not None:
            document["minFreeBytes"] = low
        candidate = tmp_path / f"{name}.json"
        candidate.write_text(json.dumps(document), encoding="utf-8")
        completed = capture((checker, "--schemafile", str(_SCHEMA), str(candidate)))
        assert completed.returncode != 0, name


def test_schema_rejects_an_extra_key(tmp_path: Path) -> None:
    """Additional properties are refused by the schema."""
    checker = require_tool("check-jsonschema")
    candidate = tmp_path / "extra.json"
    candidate.write_text(
        json.dumps(
            {
                "$schema": "./space-policy.schema.json",
                "minFreeBytes": 0,
                "maxFreeBytes": 1,
                "extra": True,
            }
        ),
        encoding="utf-8",
    )
    completed = capture((checker, "--schemafile", str(_SCHEMA), str(candidate)))
    assert completed.returncode != 0


def test_load_rejects_missing_malformed_and_invalid_data(tmp_path: Path) -> None:
    """Every missing or invalid policy raises SpaceError rather than defaulting."""
    with pytest.raises(space.SpaceError):
        space.load(tmp_path / "absent.json")
    malformed = tmp_path / "malformed.json"
    malformed.write_text("{", encoding="utf-8")
    with pytest.raises(space.SpaceError):
        space.load(malformed)
    for name, document in (
        ("extra", {"minFreeBytes": 0, "maxFreeBytes": 1, "extra": True}),
        ("negative", {"minFreeBytes": -1, "maxFreeBytes": 1}),
        ("bool", {"minFreeBytes": True, "maxFreeBytes": 1}),
        ("inverted", {"minFreeBytes": 2, "maxFreeBytes": 1}),
        ("missing", {"minFreeBytes": 0}),
        ("schema-type", {"$schema": 1, "minFreeBytes": 0, "maxFreeBytes": 1}),
    ):
        target = tmp_path / f"{name}.json"
        target.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(space.SpaceError):
            space.load(target)


def test_filesystem_path_prefers_the_existing_store_and_falls_back_to_src(
    tmp_path: Path,
) -> None:
    """The selected path is the store when present, else the repository src tree."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    store = tmp_path / "store"
    store.mkdir()
    assert space.filesystem_path(root, system=str(store)) == store
    missing = tmp_path / "absent-store"
    assert space.filesystem_path(root, system=str(missing)) == root / "src"

"""Behavior of ``nucleus.core.merge_harness_models`` across JSON, JSONC, YAML, and TOML.

Each format preserves unrelated content, replaces or inserts only the declared
slot, is idempotent, reports drift in ``--check`` mode, refuses to overwrite a
corrupt file, protects managed symlinks, and handles key placeholders and Pi env
interpolation.
"""

import json
import re
import subprocess
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
import yaml

from nucleus.core import merge_harness_models
from tests.scripts_support import REPO_ROOT, project_python

"""Public API of this test module (empty)."""
__all__ = ()

"""The merge module under test, as ``python -m`` spells it."""
_MODULE = "nucleus.core.merge_harness_models"

"""The loopback LiteLLM endpoint used in payload fixtures."""
_URL = "http://127.0.0.1:4000/v1"


@dataclass(frozen=True, slots=True)
class _Fixture:
    """One temporary registry, payload, home, and target configuration file."""

    root: Path
    home: Path
    registry: Path
    payload: Path
    target: Path


def _lines(*lines: str) -> str:
    """Join lines with Unix newlines and a trailing newline."""
    return "\n".join(lines) + "\n"


def _run_merge(
    registry: Path, home: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    """Run the merge module for one registry and home."""
    return project_python(
        (
            "-m",
            _MODULE,
            "--registry",
            str(registry),
            "--home",
            str(home),
            "--repo-root",
            str(REPO_ROOT),
            *args,
        )
    )


def test_the_merge_module_is_importable_and_exposes_the_callable_api() -> None:
    """The module lives in nucleus.core and exports the public merge surface."""
    assert Path(merge_harness_models.__file__).resolve() == (
        REPO_ROOT / "src" / "nucleus" / "core" / "merge_harness_models.py"
    )
    assert isinstance(merge_harness_models.__all__, tuple)
    assert issubclass(merge_harness_models.MergeError, ValueError)
    assert merge_harness_models.HarnessEntry.__name__ == "HarnessEntry"
    assert callable(merge_harness_models.main)
    assert callable(merge_harness_models.merge)


def _fixture(
    tmp_path: Path,
    name: str,
    *,
    path_rel: str,
    fmt: str,
    slot: Mapping[str, object],
    payload_name: str,
    payload_text: str,
    target_text: str | None = None,
    schema: str | None = None,
    version: int | None = 1,
) -> _Fixture:
    """Create a temp fixture tree and write its payload and registry."""
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    home = root / "home"
    target = home / path_rel
    payload = root / payload_name
    payload.write_text(payload_text, encoding="utf-8")
    harness = {
        "harness": name,
        "path": f"~/{path_rel}",
        "format": fmt,
        "slot": dict(slot),
        "payload": str(payload),
    }
    registry_document: dict[str, object] = {}
    if schema is not None:
        registry_document["$schema"] = schema
    if version is not None:
        registry_document["version"] = version
    registry_document["harnesses"] = [harness]
    registry = root / "registry.json"
    registry.write_text(json.dumps(registry_document), encoding="utf-8")
    if target_text is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(target_text, encoding="utf-8")
    return _Fixture(
        root=root, home=home, registry=registry, payload=payload, target=target
    )


def _dotted(data: object, expr: str) -> object:
    """Return a dotted-path value from parsed JSON."""
    current = data
    for part in expr.split("."):
        if not part:
            continue
        if isinstance(current, list):
            current = current[int(part)]
        else:
            assert isinstance(current, Mapping), expr
            current = cast("Mapping[str, object]", current)[part]
    return current


def _json_get(path: Path, expr: str) -> object:
    """Read a JSON file and return one dotted-path value."""
    return _dotted(json.loads(path.read_text(encoding="utf-8")), expr)


def _json_fixture(
    tmp_path: Path, name: str = "json", target_text: str | None = None
) -> _Fixture:
    """Build the shared JSON dotted-key fixture."""
    return _fixture(
        tmp_path,
        name,
        path_rel=".config/harness/config.json",
        fmt="json",
        slot={"kind": "dotted-key", "path": "providers.litellm"},
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            f'  "baseUrl": "{_URL}",',
            '  "models": {',
            '    "default": {',
            '      "maxInputTokens": 256000,',
            '      "maxOutputTokens": 16000',
            "    }",
            "  }",
            "}",
        ),
        target_text=target_text,
        schema="../../src/nucleus_utils/configs/harness-models.schema.json",
    )


def test_json_missing_file_create_idempotence_and_drift(tmp_path: Path) -> None:
    """A missing JSON target is created, remerges unchanged, and drift is caught."""
    fixture = _json_fixture(tmp_path)
    first = _run_merge(fixture.registry, fixture.home)
    assert first.returncode == 0 and fixture.target.is_file(), (
        f"rc={first.returncode} err={first.stderr}"
    )
    assert _json_get(fixture.target, "providers.litellm.baseUrl") == _URL
    before = fixture.target.read_bytes()
    second = _run_merge(fixture.registry, fixture.home)
    assert second.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={second.returncode} err={second.stderr}"
    )
    data = json.loads(fixture.target.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    data["providers"]["litellm"]["models"]["default"]["maxInputTokens"] = 999
    fixture.target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    drift = _run_merge(fixture.registry, fixture.home, "--check")
    assert drift.returncode != 0 and "drift" in drift.stdout, (
        f"rc={drift.returncode} out={drift.stdout} err={drift.stderr}"
    )


def test_json_merge_preserves_unrelated_keys(tmp_path: Path) -> None:
    """Unrelated top-level and nested keys survive a JSON merge."""
    fixture = _json_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            '  "unrelated": {',
            '    "keep": "yes",',
            '    "list": [1, 2, 3]',
            "  },",
            '  "providers": {',
            '    "other": {',
            '      "untouched": true',
            "    },",
            '    "litellm": {',
            '      "baseUrl": "http://old",',
            '      "models": {}',
            "    }",
            "  },",
            '  "tail": "keep-me"',
            "}",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    assert _json_get(fixture.target, "unrelated.keep") == "yes"
    assert _json_get(fixture.target, "providers.other.untouched") is True
    assert _json_get(fixture.target, "tail") == "keep-me"


def test_json_corrupt_file_errors_names_position_and_is_not_overwritten(
    tmp_path: Path,
) -> None:
    """A corrupt JSON target is rejected without changing a byte."""
    fixture = _json_fixture(tmp_path, target_text='{ "providers": { "litellm": [ }\n')
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0 and fixture.target.read_bytes() == before, (
        f"rc={result.returncode} err={result.stderr}"
    )
    assert re.search(r"line|column|parse|invalid JSON", result.stderr), result.stderr


def test_json_absent_dotted_slot_is_inserted_and_preserves_bytes(
    tmp_path: Path,
) -> None:
    """An absent dotted slot reports missing on --check, then inserts byte-safely."""
    fixture = _json_fixture(
        tmp_path,
        target_text=_lines(
            '{ "unrelated":   "keep-me",',
            '  "nested": [1, 2, 3]',
            "}",
        ),
    )
    before = fixture.target.read_text(encoding="utf-8")
    check = _run_merge(fixture.registry, fixture.home, "--check")
    assert check.returncode != 0 and "missing slot path" in check.stderr, (
        f"rc={check.returncode} err={check.stderr}"
    )
    merged = _run_merge(fixture.registry, fixture.home)
    assert merged.returncode == 0 and (
        _json_get(fixture.target, "providers.litellm.baseUrl") == _URL
    ), f"rc={merged.returncode} err={merged.stderr}"
    after = fixture.target.read_text(encoding="utf-8")
    assert after.startswith(before[0])
    assert after.endswith(before[1:])
    assert len(after) > len(before)
    inserted = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == inserted, (
        f"rc={again.returncode} err={again.stderr}"
    )
    passes = _run_merge(fixture.registry, fixture.home, "--check")
    assert passes.returncode == 0, (
        f"rc={passes.returncode} out={passes.stdout} err={passes.stderr}"
    )


def test_json_absent_leaf_key_inserted_into_existing_parent_preserves_bytes(
    tmp_path: Path,
) -> None:
    """Missing leaf insertion keeps the parent and every byte outside the slot."""
    fixture = _json_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            '  "providers": {',
            '    "other": { "keep": true }',
            "  },",
            '  "tail": "keep-me"',
            "}",
        ),
    )
    before = fixture.target.read_text(encoding="utf-8")
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    assert _json_get(fixture.target, "providers.litellm.baseUrl") == _URL
    assert _json_get(fixture.target, "providers.other.keep") is True
    assert _json_get(fixture.target, "tail") == "keep-me"
    after = fixture.target.read_text(encoding="utf-8")
    cut = before.index('"providers": {') + len('"providers": {')
    assert after[:cut] == before[:cut]
    assert after.endswith(before[cut:])


def _jsonc_fixture(
    tmp_path: Path, name: str = "jsonc", target_text: str | None = None
) -> _Fixture:
    """Build the shared JSONC dotted-key fixture."""
    return _fixture(
        tmp_path,
        name,
        path_rel=".config/opencode/opencode.jsonc",
        fmt="jsonc",
        slot={"kind": "dotted-key", "path": "provider.litellm"},
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            '  "npm": "@ai-sdk/openai-compatible",',
            '  "options": {',
            f'    "baseURL": "{_URL}"',
            "  }",
            "}",
        ),
        target_text=target_text,
        version=1,
    )


def test_jsonc_merge_preserves_comments_and_is_idempotent(tmp_path: Path) -> None:
    """JSONC comments and unrelated keys survive; remerge does not rewrite."""
    fixture = _jsonc_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            "  // top comment should survive",
            '  "provider": {',
            '    "other": {',
            '      "keep": true',
            "    },",
            '    "litellm": {',
            "      // old value comment inside owned value may change; outside must survive",
            '      "options": {',
            '        "baseURL": "http://old"',
            "      }",
            "    }",
            "  },",
            "  // tail comment should survive",
            '  "ui": {',
            '    "theme": "dark"',
            "  }",
            "}",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    for needle in (
        "// top comment should survive",
        "// tail comment should survive",
        '"theme": "dark"',
        f'"baseURL": "{_URL}"',
    ):
        assert needle in text, text
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )


def test_jsonc_corrupt_file_errors_and_is_not_overwritten(tmp_path: Path) -> None:
    """A broken JSONC target is rejected without changing the file."""
    fixture = _jsonc_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            '  "provider": {',
            '    "litellm": { broken',
            "  }",
            "}",
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0 and fixture.target.read_bytes() == before, (
        f"rc={result.returncode} err={result.stderr}"
    )


def test_jsonc_trailing_commas_and_escaped_strings_survive(tmp_path: Path) -> None:
    """Trailing commas and escaped quotes/comma strings outside the slot survive."""
    target_text = _lines(
        "{",
        "  // trailing comma probe",
        '  "provider": {',
        '    "other": {',
        '      "keep": true,',
        "    },",
        '    "litellm": {',
        '      "options": {',
        '        "baseURL": "http://old",',
        "      }",
        "    },",
        "  },",
        '  "plugins": [',
        '    "first",',
        '    "escaped \\"comma,\\" stays",',
        "  ],",
        "}",
    )
    expected = _lines(
        "{",
        "  // trailing comma probe",
        '  "provider": {',
        '    "other": {',
        '      "keep": true,',
        "    },",
        '    "litellm": {',
        '      "npm": "@ai-sdk/openai-compatible",',
        '      "options": {',
        f'        "baseURL": "{_URL}"',
        "      }",
        "    },",
        "  },",
        '  "plugins": [',
        '    "first",',
        '    "escaped \\"comma,\\" stays",',
        "  ],",
        "}",
    )
    fixture = _jsonc_fixture(tmp_path, target_text=target_text)
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    assert fixture.target.read_text(encoding="utf-8") == expected, (
        fixture.target.read_text(encoding="utf-8")
    )


def test_jsonc_double_comma_fails_and_names_parse_failure(tmp_path: Path) -> None:
    """A double comma is a parse error that leaves the source untouched."""
    fixture = _jsonc_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            '  "provider": {',
            '    "litellm": {',
            '      "options": {',
            '        "baseURL": "http://old",,',
            "      }",
            "    }",
            "  }",
            "}",
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0 and fixture.target.read_bytes() == before, (
        f"rc={result.returncode} err={result.stderr}"
    )
    assert re.search(r"line|column|invalid JSON", result.stderr), result.stderr


def test_jsonc_absent_slot_inserted_without_touching_comments_or_commas(
    tmp_path: Path,
) -> None:
    """Absent JSONC slot insertion preserves comments, trailing commas, and keys."""
    fixture = _jsonc_fixture(
        tmp_path,
        target_text=_lines(
            "{",
            "  // keep top comment",
            '  "plugin": "keep", // keep inline comment',
            '  "provider": {',
            "    // keep inner comment",
            '    "other": true,',
            "  },",
            "}",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    for needle in (
        f'"baseURL": "{_URL}"',
        "// keep top comment",
        '"plugin": "keep", // keep inline comment',
        "// keep inner comment",
        '"other": true,',
    ):
        assert needle in text, text
    inserted = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == inserted, (
        f"rc={again.returncode} err={again.stderr}"
    )
    passes = _run_merge(fixture.registry, fixture.home, "--check")
    assert passes.returncode == 0, (
        f"rc={passes.returncode} out={passes.stdout} err={passes.stderr}"
    )


def _yaml_fixture(
    tmp_path: Path, name: str = "yaml", target_text: str | None = None
) -> _Fixture:
    """Build the shared YAML named-list-item fixture."""
    return _fixture(
        tmp_path,
        name,
        path_rel=".hermes/config.yaml",
        fmt="yaml",
        slot={
            "kind": "yaml-named-item",
            "listKey": "custom_providers",
            "itemKey": "name",
            "itemName": "litellm",
        },
        payload_name="payload.yaml",
        payload_text=_lines(
            "name: litellm",
            f"base_url: {_URL}",
            "models:",
            "  - default",
            "  - default-free",
        ),
        target_text=target_text,
        version=1,
    )


def test_yaml_merge_preserves_unrelated_list_item_comment_and_key(
    tmp_path: Path,
) -> None:
    """YAML merge replaces only the owned list item and catches one-token drift."""
    fixture = _yaml_fixture(
        tmp_path,
        target_text=_lines(
            "# top-level comment",
            "custom_providers:",
            "  - name: other-provider",
            "    base_url: https://example.invalid",
            "    # keep this comment",
            "  - name: litellm",
            "    base_url: http://old",
            "    models:",
            "      - stale",
            "other_key: keep-me",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    for needle in (
        "other-provider",
        "other_key: keep-me",
        "# keep this comment",
        f"base_url: {_URL}",
        "default-free",
    ):
        assert needle in text, text
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )
    fixture.target.write_text(
        fixture.target.read_text(encoding="utf-8").replace("default-free", "drifted"),
        encoding="utf-8",
    )
    drift = _run_merge(fixture.registry, fixture.home, "--check")
    assert drift.returncode != 0 and "drift" in drift.stdout, (
        f"rc={drift.returncode} out={drift.stdout} err={drift.stderr}"
    )


def test_yaml_corrupt_file_errors_and_is_not_overwritten(tmp_path: Path) -> None:
    """A malformed YAML target is rejected without a write."""
    fixture = _yaml_fixture(
        tmp_path,
        target_text=_lines(
            "custom_providers:",
            "  - name: litellm",
            "    base_url: [unterminated",
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0 and fixture.target.read_bytes() == before, (
        f"rc={result.returncode} err={result.stderr}"
    )


def test_yaml_inline_empty_list_is_present_and_not_overwritten(
    tmp_path: Path,
) -> None:
    """An inline empty list is an existing key, not a missing key to append."""
    fixture = _yaml_fixture(
        tmp_path,
        name="yaml-inline-empty",
        target_text=_lines(
            "# top-level comment",
            "custom_providers: []  # keep inline empty list",
            "other_key: keep-me",
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0, f"rc={result.returncode} err={result.stderr}"
    assert "missing YAML item" in result.stderr, result.stderr
    assert fixture.target.read_bytes() == before


def test_yaml_missing_key_selection_and_unrelated_error_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a missing list key appends; unrelated MergeErrors propagate unchanged."""
    path = tmp_path / "config.yaml"
    text = _lines("other_key: keep-me")
    assert (
        merge_harness_models._yaml_item_range(
            text, "custom_providers", "name", "litellm", path
        )
        is None
    )
    slot = {
        "kind": "yaml-named-item",
        "listKey": "custom_providers",
        "itemKey": "name",
        "itemName": "litellm",
    }
    value = {"name": "litellm", "base_url": _URL}
    appended = merge_harness_models._replace_yaml_named_item(text, slot, value, path)
    assert "custom_providers:" in appended and f"base_url: {_URL}" in appended

    def _raise_unrelated(
        _text: str, _list_key: str, _item_key: str, _item_name: str, _path: Path
    ) -> tuple[int, int] | None:
        """Raise a MergeError whose message looks like a missing-key failure."""
        raise merge_harness_models.MergeError("missing YAML key: unrelated failure")

    monkeypatch.setattr(merge_harness_models, "_yaml_item_range", _raise_unrelated)
    with pytest.raises(merge_harness_models.MergeError, match="unrelated failure"):
        merge_harness_models._replace_yaml_named_item(
            _lines(
                "custom_providers:",
                "  - name: litellm",
                "    base_url: http://old",
            ),
            slot,
            value,
            path,
        )


def test_yaml_absent_list_key_appends_and_preserves_bytes(tmp_path: Path) -> None:
    """A missing YAML list key reports missing on --check, then appends."""
    fixture = _yaml_fixture(
        tmp_path,
        target_text=_lines("# top-level comment", "other_key: keep-me"),
    )
    before = fixture.target.read_text(encoding="utf-8")
    check = _run_merge(fixture.registry, fixture.home, "--check")
    assert check.returncode != 0 and "missing YAML key" in check.stderr, (
        f"rc={check.returncode} err={check.stderr}"
    )
    merged = _run_merge(fixture.registry, fixture.home)
    assert merged.returncode == 0, f"rc={merged.returncode} err={merged.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    for needle in (
        "# top-level comment",
        "other_key: keep-me",
        f"base_url: {_URL}",
        "default-free",
    ):
        assert needle in text, text
    after = fixture.target.read_text(encoding="utf-8")
    assert after.startswith(before)
    assert len(after) > len(before)
    appended = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == appended, (
        f"rc={again.returncode} err={again.stderr}"
    )
    passes = _run_merge(fixture.registry, fixture.home, "--check")
    assert passes.returncode == 0, (
        f"rc={passes.returncode} out={passes.stdout} err={passes.stderr}"
    )


def test_yaml_missing_target_creation(tmp_path: Path) -> None:
    """A missing YAML target is created with only the owned list item."""
    fixture = _yaml_fixture(tmp_path, name="yaml-new")
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0 and fixture.target.is_file(), (
        f"rc={result.returncode} err={result.stderr}"
    )
    loaded = _parse_yaml(fixture.target)
    assert set(loaded) == {"custom_providers"}
    items = cast("list[Mapping[str, object]]", loaded["custom_providers"])
    assert [item["name"] for item in items] == ["litellm"]
    assert items[0]["base_url"] == _URL

    second = _yaml_fixture(tmp_path, name="yaml-missing")
    created = _run_merge(second.registry, second.home)
    assert created.returncode == 0 and second.target.is_file(), (
        f"rc={created.returncode} err={created.stderr}"
    )
    text = second.target.read_text(encoding="utf-8")
    assert "default-free" in text, text
    before = second.target.read_bytes()
    again = _run_merge(second.registry, second.home)
    assert again.returncode == 0 and second.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )
    passes = _run_merge(second.registry, second.home, "--check")
    assert passes.returncode == 0, (
        f"rc={passes.returncode} out={passes.stdout} err={passes.stderr}"
    )


def _parse_yaml(path: Path) -> Mapping[str, object]:
    """Parse one YAML mapping from ``path``."""
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping), str(loaded)
    return cast("Mapping[str, object]", loaded)


def _toml_fixture(
    tmp_path: Path, name: str = "toml", target_text: str | None = None
) -> _Fixture:
    """Build the shared TOML provider-table fixture."""
    return _fixture(
        tmp_path,
        name,
        path_rel=".codex/config.toml",
        fmt="toml",
        slot={
            "kind": "toml-provider-table",
            "topLevelKey": "model_provider",
            "table": "model_providers.litellm",
        },
        payload_name="payload.toml",
        payload_text=_lines(
            'model_provider = "litellm"',
            "",
            "[model_providers.litellm]",
            'name = "litellm"',
            f'base_url = "{_URL}"',
            'wire_api = "responses"',
        ),
        target_text=target_text,
        version=1,
    )


def test_toml_merge_preserves_unrelated_sections_and_detects_drift(
    tmp_path: Path,
) -> None:
    """TOML merge replaces only owned key/table and reports one-token drift."""
    fixture = _toml_fixture(
        tmp_path,
        target_text=_lines(
            "# top comment",
            'model = "old-model"',
            'model_provider = "old-provider"',
            "",
            "[profile.dev]",
            'model = "keep-me"',
            "",
            "[model_providers.litellm]",
            'name = "litellm"',
            'base_url = "http://old"',
            'wire_api = "responses"',
            "",
            "[other.section]",
            "keep = true",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    for needle in (
        "# top comment",
        "[profile.dev]",
        'model = "keep-me"',
        "[other.section]",
        "keep = true",
        'model_provider = "litellm"',
        f'base_url = "{_URL}"',
    ):
        assert needle in text, text
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )
    fixture.target.write_text(
        fixture.target.read_text(encoding="utf-8").replace(
            "127.0.0.1:4000", "127.0.0.1:9999"
        ),
        encoding="utf-8",
    )
    drift = _run_merge(fixture.registry, fixture.home, "--check")
    assert drift.returncode != 0 and "drift" in drift.stdout, (
        f"rc={drift.returncode} out={drift.stdout} err={drift.stderr}"
    )


def test_toml_corrupt_file_errors_and_is_not_overwritten(tmp_path: Path) -> None:
    """A malformed TOML target is rejected without a write."""
    fixture = _toml_fixture(
        tmp_path,
        target_text=_lines(
            'model_provider = "litellm"',
            "[model_providers.litellm",
            'name = "broken"',
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode != 0 and fixture.target.read_bytes() == before, (
        f"rc={result.returncode} err={result.stderr}"
    )


def test_toml_check_reports_drift_for_multiline_top_level_values(
    tmp_path: Path,
) -> None:
    """--check parses multiline top-level values and reports drift without writing."""
    subcases: tuple[tuple[str, str], ...] = (
        (
            "array",
            _lines(
                "model_provider = [",
                '  "old-provider",',
                "]  # keep trailing comment",
                "",
                "[model_providers.litellm]",
                'name = "litellm"',
                f'base_url = "{_URL}"',
                'wire_api = "responses"',
            ),
        ),
        (
            "multiline-string",
            _lines(
                'model_provider = """',
                "old-provider",
                '"""  # keep trailing comment',
                "",
                "[model_providers.litellm]",
                'name = "litellm"',
                f'base_url = "{_URL}"',
                'wire_api = "responses"',
            ),
        ),
    )
    for name, target_text in subcases:
        fixture = _toml_fixture(
            tmp_path, name=f"toml-check-multiline-{name}", target_text=target_text
        )
        before = fixture.target.read_bytes()
        check = _run_merge(fixture.registry, fixture.home, "--check")
        assert check.returncode != 0, (
            f"{name}: rc={check.returncode} out={check.stdout} err={check.stderr}"
        )
        assert "slot drift" in check.stdout, (
            f"{name}: out={check.stdout} err={check.stderr}"
        )
        assert "invalid TOML scalar" not in check.stderr, (
            f"{name}: out={check.stdout} err={check.stderr}"
        )
        assert fixture.target.read_bytes() == before


def test_toml_top_level_key_replacement_spans_multiline_values(
    tmp_path: Path,
) -> None:
    """A multiline old value is replaced whole while surrounding comments survive."""
    subcases: tuple[tuple[str, str], ...] = (
        (
            "array",
            _lines(
                "# top comment",
                'model_provider = "litellm"',
                "notify = [",
                '  "STALE-OLD-VALUE-one",',
                "  # STALE-OLD-COMMENT inside old value",
                '  "STALE-OLD-VALUE-two",',
                "]  # keep trailing comment",
                "",
                "[profile.dev]",
                'model = "keep-me"',
            ),
        ),
        (
            "inline-table",
            _lines(
                "# top comment",
                'model_provider = "litellm"',
                'notify = { command = "STALE-OLD-VALUE", args = ["x", "y"], nested = { n = 1 } }  # keep trailing comment',
                "",
                "[profile.dev]",
                'model = "keep-me"',
            ),
        ),
        (
            "multiline-basic-string",
            _lines(
                "# top comment",
                'model_provider = "litellm"',
                '  notify = """',
                "STALE-OLD-VALUE",
                '"""  # keep trailing comment',
                "",
                "[profile.dev]",
                'model = "keep-me"',
            ),
        ),
        (
            "multiline-literal-string",
            _lines(
                "# top comment",
                'model_provider = "litellm"',
                "notify = '''",
                "STALE-OLD-VALUE",
                "'''  # keep trailing comment",
                "",
                "[profile.dev]",
                'model = "keep-me"',
            ),
        ),
    )
    expected_notify = [
        "nucleus",
        "utils",
        "harness",
        "send-notification",
        "codex",
        "needs-input",
    ]
    for name, target_text in subcases:
        fixture = _notify_fixture(
            tmp_path, name=f"toml-multiline-{name}", target_text=target_text
        )
        result = _run_merge(fixture.registry, fixture.home)
        assert result.returncode == 0, (
            f"{name}: rc={result.returncode} err={result.stderr}"
        )
        text = fixture.target.read_text(encoding="utf-8")
        original = tomllib.loads(target_text)
        merged = tomllib.loads(text)
        assert merged == {**original, "notify": expected_notify}, (name, text)
        assert [k for k in merged if k != "notify"] == [
            k for k in original if k != "notify"
        ], (name, text)
        assert "STALE-OLD" not in text, (name, text)
        assert "# top comment" in text, (name, text)
        assert 'model = "keep-me"' in text, (name, text)
        assert any(
            "notify =" in line and "# keep trailing comment" in line
            for line in text.splitlines()
        ), (name, text)


def test_toml_invalid_replacement_raises_and_leaves_target_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A splice producing invalid TOML raises MergeError and never writes the target."""
    target_path = tmp_path / "config.toml"
    with pytest.raises(merge_harness_models.MergeError, match="invalid TOML"):
        merge_harness_models._replace_toml_top_level_key(
            'notify = ["old"]\n', "notify", ["\ud800"], target_path
        )
    fixture = _notify_fixture(
        tmp_path,
        name="toml-invalid-splice",
        target_text=_lines('notify = ["old"]', 'model_provider = "litellm"'),
    )
    before = fixture.target.read_bytes()
    monkeypatch.setattr(
        merge_harness_models, "_toml_scalar", lambda _value, _path: json.dumps("\ud800")
    )
    entry = merge_harness_models._load_registry(fixture.registry)[0]
    changed, errors = merge_harness_models._process_entry(
        entry, REPO_ROOT, fixture.home, False, None
    )
    assert changed == []
    assert errors and "invalid TOML" in errors[0], errors
    assert fixture.target.read_bytes() == before


def test_toml_missing_target_is_created(tmp_path: Path) -> None:
    """A missing TOML target is created with the owned key."""
    fixture = _toml_fixture(tmp_path, name="toml-missing")
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0 and fixture.target.is_file(), (
        f"rc={result.returncode} err={result.stderr}"
    )
    text = fixture.target.read_text(encoding="utf-8")
    assert 'model_provider = "litellm"' in text, text


def _array_fixture(tmp_path: Path) -> _Fixture:
    """Build the shared VS Code named-array-item fixture."""
    return _fixture(
        tmp_path,
        "arr",
        path_rel=".config/Code/User/chatLanguageModels.json",
        fmt="json",
        slot={
            "kind": "named-array-item",
            "arrayPath": "$",
            "matchKey": "name",
            "matchValue": "LiteLLM",
        },
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            '  "name": "LiteLLM",',
            '  "vendor": "litellm",',
            '  "models": [',
            '    { "id": "default" }',
            "  ]",
            "}",
        ),
        target_text=_lines(
            "[",
            "  {",
            '    "name": "Other",',
            '    "vendor": "other",',
            '    "models": [',
            '      { "id": "keep" }',
            "    ]",
            "  },",
            "  {",
            '    "name": "LiteLLM",',
            '    "vendor": "old",',
            '    "models": []',
            "  }",
            "]",
        ),
        schema="../../src/nucleus_utils/configs/harness-models.schema.json",
        version=1,
    )


def test_named_array_item_replaces_owned_item_and_detects_drift(
    tmp_path: Path,
) -> None:
    """Named-array-item replacement keeps other items, is idempotent, and checks drift."""
    fixture = _array_fixture(tmp_path)
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    assert '"vendor": "other"' in text and '"vendor": "litellm"' in text, text
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )
    data = json.loads(fixture.target.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    for item in data:
        if isinstance(item, dict) and item.get("name") == "LiteLLM":
            item["vendor"] = "drift"
    fixture.target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    drift = _run_merge(fixture.registry, fixture.home, "--check")
    assert drift.returncode != 0 and "drift" in drift.stdout, (
        f"rc={drift.returncode} out={drift.stdout} err={drift.stderr}"
    )


def test_named_array_item_replaces_nested_array_path(tmp_path: Path) -> None:
    """Named-array-item replacement locates a nested arrayPath instead of root."""
    fixture = _fixture(
        tmp_path,
        "arr-nested",
        path_rel=".config/Code/User/chatLanguageModels.json",
        fmt="json",
        slot={
            "kind": "named-array-item",
            "arrayPath": "models.entries",
            "matchKey": "name",
            "matchValue": "LiteLLM",
        },
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            '  "name": "LiteLLM",',
            '  "vendor": "litellm"',
            "}",
        ),
        target_text=_lines(
            "{",
            '  "models": {',
            '    "entries": [',
            '      { "name": "Other", "vendor": "other" },',
            "      {",
            '        "name": "LiteLLM",',
            '        "vendor": "old"',
            "      }",
            "    ]",
            "  },",
            '  "tail": "keep-me"',
            "}",
        ),
        schema="../../src/nucleus_utils/configs/harness-models.schema.json",
        version=1,
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    data = cast(
        "Mapping[str, object]",
        json.loads(fixture.target.read_text(encoding="utf-8")),
    )
    assert _dotted(data, "tail") == "keep-me"
    entries = cast("list[Mapping[str, object]]", _dotted(data, "models.entries"))
    assert [(entry["name"], entry["vendor"]) for entry in entries] == [
        ("Other", "other"),
        ("LiteLLM", "litellm"),
    ]
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )


def test_dotted_key_missing_target_created_with_only_owned_slot(
    tmp_path: Path,
) -> None:
    """A brand-new dotted-key target is created with only the owned slot."""
    fixture = _json_fixture(tmp_path, name="json-new")
    new_home = tmp_path / "json-new-home"
    assert not new_home.exists()
    result = _run_merge(fixture.registry, new_home)
    target = new_home / ".config/harness/config.json"
    assert (
        result.returncode == 0
        and target.is_file()
        and _dotted(json.loads(target.read_text(encoding="utf-8")), "providers")
    ), f"rc={result.returncode} err={result.stderr}"
    data = cast("Mapping[str, object]", json.loads(target.read_text(encoding="utf-8")))
    assert set(data) == {"providers"}
    providers = cast("Mapping[str, object]", data["providers"])
    assert set(providers) == {"litellm"}
    litellm = cast("Mapping[str, object]", providers["litellm"])
    assert litellm["baseUrl"] == _URL


def test_symlink_write_refusal_and_check_drift(tmp_path: Path) -> None:
    """A managed symlink is no-op when correct, refused on drift, and reported by --check."""
    fixture = _json_fixture(tmp_path, name="link")
    created = _run_merge(fixture.registry, fixture.home)
    assert created.returncode == 0 and fixture.target.is_file(), (
        f"rc={created.returncode} err={created.stderr}"
    )
    source = fixture.root / "symlink-source.json"
    fixture.target.replace(source)
    fixture.target.symlink_to(source)
    before = source.read_bytes()
    result = _run_merge(fixture.registry, fixture.home)
    assert (
        result.returncode == 0
        and fixture.target.is_symlink()
        and source.read_bytes() == before
    ), f"rc={result.returncode} err={result.stderr}"
    data = cast("dict[str, object]", json.loads(source.read_text(encoding="utf-8")))
    providers = cast("dict[str, object]", data["providers"])
    litellm = cast("dict[str, object]", providers["litellm"])
    litellm["baseUrl"] = "http://127.0.0.1:9999/v1"
    source.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    drift_before = source.read_bytes()
    refused = _run_merge(fixture.registry, fixture.home)
    assert (
        refused.returncode != 0
        and "refusing to write through managed symlink" in refused.stderr
        and str(fixture.target) in refused.stderr
        and "update the tracked source" in refused.stderr
        and source.read_bytes() == drift_before
    ), f"rc={refused.returncode} err={refused.stderr}"
    check = _run_merge(fixture.registry, fixture.home, "--check")
    assert (
        check.returncode != 0
        and "slot drift" in check.stdout
        and source.read_bytes() == drift_before
    ), f"rc={check.returncode} out={check.stdout} err={check.stderr}"


def _notify_fixture(
    tmp_path: Path, name: str = "toml-notify", target_text: str | None = None
) -> _Fixture:
    """Build the shared TOML notify-key fixture."""
    return _fixture(
        tmp_path,
        name,
        path_rel=".codex/config.toml",
        fmt="toml",
        slot={"kind": "toml-notify", "key": "notify"},
        payload_name="payload.toml",
        payload_text=_lines(
            'notify = ["nucleus", "utils", "harness", "send-notification", "codex", "needs-input"]'
        ),
        target_text=target_text,
        version=1,
    )


def test_toml_notify_replaces_key_preserves_context_and_detects_drift(
    tmp_path: Path,
) -> None:
    """The notify slot is replaced, unrelated content survives, and drift is detected."""
    fixture = _notify_fixture(
        tmp_path,
        target_text=_lines(
            "# top comment",
            'model_provider = "litellm"',
            "",
            "[profile.dev]",
            'model = "keep-me"',
            "",
            "[model_providers.litellm]",
            'name = "litellm"',
            f'base_url = "{_URL}"',
            "",
            "[other.section]",
            "keep = true",
        ),
    )
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    assert (
        'notify = ["nucleus", "utils", "harness", "send-notification", "codex", "needs-input"]'
        in text
    ), text
    for needle in (
        "# top comment",
        'model_provider = "litellm"',
        "[profile.dev]",
        'model = "keep-me"',
        f'base_url = "{_URL}"',
        "[other.section]",
        "keep = true",
    ):
        assert needle in text, text
    before = fixture.target.read_bytes()
    again = _run_merge(fixture.registry, fixture.home)
    assert again.returncode == 0 and fixture.target.read_bytes() == before, (
        f"rc={again.returncode} err={again.stderr}"
    )
    fixture.target.write_text(
        fixture.target.read_text(encoding="utf-8").replace(
            '"needs-input"', '"approval"'
        ),
        encoding="utf-8",
    )
    drift = _run_merge(fixture.registry, fixture.home, "--check")
    assert drift.returncode != 0 and "drift" in drift.stdout, (
        f"rc={drift.returncode} out={drift.stdout} err={drift.stderr}"
    )


def test_toml_notify_check_reports_drift_without_writing(tmp_path: Path) -> None:
    """--check reports slot drift for an existing target and leaves it untouched."""
    fixture = _notify_fixture(
        tmp_path,
        name="notify-check",
        target_text=_lines(
            "# top comment",
            'notify = ["old-only"]  # keep',
            'model_provider = "litellm"',
        ),
    )
    before = fixture.target.read_bytes()
    result = _run_merge(fixture.registry, fixture.home, "--check")
    assert result.returncode != 0, f"rc={result.returncode} err={result.stderr}"
    assert "slot drift" in result.stdout and str(fixture.target) in result.stdout, (
        f"out={result.stdout} err={result.stderr}"
    )
    assert fixture.target.read_bytes() == before


def test_toml_notify_missing_target_and_corrupt_file(tmp_path: Path) -> None:
    """A missing notify target is created; a corrupt one is left untouched."""
    fixture = _notify_fixture(tmp_path, name="notify-missing")
    missing_home = tmp_path / "toml-notify-missing-home"
    result = _run_merge(fixture.registry, missing_home)
    target = missing_home / ".codex/config.toml"
    assert result.returncode == 0 and target.is_file(), (
        f"rc={result.returncode} err={result.stderr}"
    )
    assert (
        'notify = ["nucleus", "utils", "harness", "send-notification", "codex", "needs-input"]'
        in target.read_text(encoding="utf-8")
    )
    corrupt = _notify_fixture(
        tmp_path,
        name="notify-corrupt",
        target_text=_lines('notify = ["nucleus"'),
    )
    before = corrupt.target.read_bytes()
    failed = _run_merge(corrupt.registry, corrupt.home)
    assert failed.returncode != 0 and corrupt.target.read_bytes() == before, (
        f"rc={failed.returncode} err={failed.stderr}"
    )


def test_placeholder_substitution_and_keyfile_errors(tmp_path: Path) -> None:
    """The LiteLLM placeholder resolves, --check resolves too, and key errors are hard."""
    fixture = _fixture(
        tmp_path,
        "placeholder",
        path_rel=".config/harness/placeholder.json",
        fmt="json",
        slot={"kind": "dotted-key", "path": "providers.litellm"},
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            '  "apiKey": "__NUCLEUS_LITELLM_MASTER_KEY__",',
            f'  "baseURL": "{_URL}"',
            "}",
        ),
        target_text='{"providers":{}}\n',
        version=None,
    )
    key_file = fixture.root / "litellm-master-key"
    key_file.write_text("test-litellm-master-key\n", encoding="utf-8")
    result = _run_merge(
        fixture.registry,
        fixture.home,
        "--litellm-master-key-file",
        str(key_file),
    )
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    text = fixture.target.read_text(encoding="utf-8")
    assert (
        _json_get(fixture.target, "providers.litellm.apiKey")
        == "test-litellm-master-key"
    )
    assert "__NUCLEUS_LITELLM_MASTER_KEY__" not in text
    check = _run_merge(
        fixture.registry,
        fixture.home,
        "--check",
        "--litellm-master-key-file",
        str(key_file),
    )
    assert check.returncode == 0, (
        f"rc={check.returncode} out={check.stdout} err={check.stderr}"
    )
    missing_arg = _run_merge(fixture.registry, fixture.home)
    assert (
        missing_arg.returncode != 0
        and "no --litellm-master-key-file was provided" in missing_arg.stderr
    ), f"rc={missing_arg.returncode} err={missing_arg.stderr}"
    missing_path = fixture.root / "no-such-key"
    missing_file = _run_merge(
        fixture.registry,
        fixture.home,
        "--litellm-master-key-file",
        str(missing_path),
    )
    assert (
        missing_file.returncode != 0
        and "litellm master key file not found" in missing_file.stderr
        and str(missing_path) in missing_file.stderr
    ), f"rc={missing_file.returncode} err={missing_file.stderr}"


def test_pi_env_interpolation_is_left_literal(tmp_path: Path) -> None:
    """Pi's env placeholder stays literal with or without a key file, and no sk- leaks."""
    fixture = _fixture(
        tmp_path,
        "pi",
        path_rel=".pi/agent/models.json",
        fmt="json",
        slot={"kind": "dotted-key", "path": "providers.litellm"},
        payload_name="payload.json",
        payload_text=_lines(
            "{",
            '  "apiKey": "${LITELLM_MASTER_KEY}",',
            f'  "baseUrl": "{_URL}",',
            '  "models": [',
            '    {"id": "default"}',
            "  ]",
            "}",
        ),
        target_text='{"providers":{}}\n',
        version=None,
    )
    key_file = fixture.root / "pi-master-key"
    key_file.write_text("test-litellm-master-key\n", encoding="utf-8")
    result = _run_merge(fixture.registry, fixture.home)
    assert result.returncode == 0, f"rc={result.returncode} err={result.stderr}"
    assert (
        _json_get(fixture.target, "providers.litellm.apiKey") == "${LITELLM_MASTER_KEY}"
    )
    assert "sk-" not in fixture.target.read_text(encoding="utf-8")
    with_key = _run_merge(
        fixture.registry,
        fixture.home,
        "--litellm-master-key-file",
        str(key_file),
    )
    assert with_key.returncode == 0 and (
        _json_get(fixture.target, "providers.litellm.apiKey") == "${LITELLM_MASTER_KEY}"
    ), f"rc={with_key.returncode} err={with_key.stderr}"

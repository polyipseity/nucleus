"""Tests that the Windows DSC documents are DSC v3 documents."""

import pathlib
import re
from collections.abc import Mapping
from typing import cast

from nucleus.core.jsonio import JSON
from nucleus.dsc import document

"""Public API of this test module (empty)."""
__all__ = ()

"""The checkout root, four levels above this test module."""
_ROOT = pathlib.Path(__file__).resolve().parents[4]

"""The directory holding the Windows host's DSC documents."""
_WINDOWS = _ROOT / "src" / "nucleus_windows" / "host"

"""The schema URI every DSC v3 document declares."""
_V3_SCHEMA = "https://aka.ms/dsc/schemas/v3/bundled/config/document.json"

"""The top-level resource types the v3 documents may declare."""
_TOP_LEVEL_TYPES = frozenset(
    {
        "Microsoft.WinGet/Package",
        "Microsoft.Windows/Registry",
        "Microsoft.Windows/WindowsPowerShell",
    }
)

"""The adapter resource type that wraps a Windows PowerShell DSC resource."""
_ADAPTER_TYPE = "Microsoft.Windows/WindowsPowerShell"

"""The nested resource types an adapter may wrap."""
_NESTED_TYPES = frozenset(
    {
        "Microsoft.Windows.Environment/Variable",
        "Microsoft.Windows.Settings/TaskScheduler",
        "Microsoft.Windows.Settings/Taskbar",
        "Microsoft.Windows.Settings/Firewall",
        "Microsoft.Windows.Settings/DeveloperMode",
        "OpenDsc.Windows/OptionalFeature",
        "PSDscResources/Script",
    }
)

"""The registry value tags allowed in a Registry resource's valueData."""
_REGISTRY_VALUE_TYPES = frozenset({"String", "DWord"})

"""The schema pattern every dependsOn entry must match."""
_DEPENDS_ON_EXPRESSION = re.compile(
    r"^\[resourceId\(\s*'(\w+(?:\.\w+){0,2}/\w+)'\s*,\s*'([a-zA-Z0-9 ]+)'\s*\)\]$"
)

"""The two raw-text markers that identify the v0.2 dialect."""
_V0_2_MARKERS = ("configuration-schema/0.2", "configurationVersion")

"""The per-document instance counts recorded before the v3 conversion."""
_EXPECTED_COUNTS = {
    "system/computer-name.dsc.yml": 1,
    "system/developer-mode.dsc.yml": 1,
    "system/env.dsc.yml": 22,
    "system/firewall.dsc.yml": 1,
    "system/font-substitutes.dsc.yml": 3,
    "system/hyperv.dsc.yml": 1,
    "system/long-paths.dsc.yml": 1,
    "system/packages.dsc.yml": 97,
    "system/power-policy.dsc.yml": 1,
    "system/remote-desktop.dsc.yml": 2,
    "system/scheduler-user.dsc.yml": 3,
    "system/scheduler.dsc.yml": 7,
    "system/storage-sense.dsc.yml": 5,
    "system/taskbar.dsc.yml": 1,
    "user/context-manual.dsc.yml": 4,
    "user/context-optimize-pdf.dsc.yml": 10,
    "user/context-strip-metadata.dsc.yml": 12,
    "user/env.dsc.yml": 16,
    "user/explorer.dsc.yml": 11,
    "user/screen-saver.dsc.yml": 3,
    "user/shell.dsc.yml": 1,
    "user/wallpaper.dsc.yml": 2,
}


def _documents() -> tuple[pathlib.Path, ...]:
    """Return every Windows DSC document in sorted order."""
    return tuple(sorted(_WINDOWS.rglob("*.dsc.yml")))


def _resource_entries(
    loaded: document.DscDocument,
) -> list[tuple[str, str, Mapping[str, JSON], tuple[str, ...]]]:
    """Return the top-level and nested resources in file order."""
    entries: list[tuple[str, str, Mapping[str, JSON], tuple[str, ...]]] = []

    def visit(
        name: str,
        kind: str,
        properties: Mapping[str, JSON],
        depends_on: tuple[str, ...],
    ) -> None:
        """Append one resource and recurse into its nested resources list."""
        entries.append((name, kind, properties, depends_on))
        nested = properties.get("resources")
        if not isinstance(nested, list):
            return
        for raw in cast("list[JSON]", nested):
            item = cast("Mapping[str, JSON]", raw)
            child_properties = item.get("properties")
            assert isinstance(child_properties, Mapping), item.get("name")
            raw_depends_on = item.get("dependsOn", [])
            assert isinstance(raw_depends_on, list), item.get("name")
            visit(
                cast("str", item["name"]),
                cast("str", item["type"]),
                cast("Mapping[str, JSON]", child_properties),
                tuple(cast("list[str]", raw_depends_on)),
            )

    for resource in loaded.resources:
        visit(resource.name, resource.type, resource.properties, resource.depends_on)
    return entries


def _has_key(value: JSON, key: str) -> bool:
    """Return whether ``key`` appears anywhere in the JSON-shaped ``value``."""
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, JSON]", value)
        return key in mapping or any(_has_key(item, key) for item in mapping.values())
    if isinstance(value, list):
        return any(_has_key(item, key) for item in cast("list[JSON]", value))
    return False


def _leaf_count(resource: document.DscResource) -> int:
    """Return the number of leaf instances under ``resource``."""
    nested = resource.properties.get("resources")
    if isinstance(nested, list):
        resources = cast("list[Mapping[str, JSON]]", nested)
        return sum(
            _leaf_count(
                document.DscResource(
                    name=cast("str", item["name"]),
                    type=cast("str", item["type"]),
                    properties=cast("Mapping[str, JSON]", item.get("properties", {})),
                    metadata=cast("Mapping[str, JSON]", item.get("metadata", {})),
                    depends_on=(),
                    extra={},
                )
            )
            for item in resources
        )
    return 1


def test_every_windows_document_loads_as_v3() -> None:
    """Every Windows document loads through the v3 loader with the v3 schema."""
    paths = _documents()
    assert paths
    for path in paths:
        loaded = document.load(path)
        assert loaded.schema == _V3_SCHEMA, path
        assert loaded.resources, path


def test_every_resource_uses_a_documented_v3_type() -> None:
    """Every top-level resource uses a v3 type and every adapter child a nested type."""
    for path in _documents():
        loaded = document.load(path)
        for resource in loaded.resources:
            assert resource.type in _TOP_LEVEL_TYPES, f"{path}: {resource.name}"
            nested = resource.properties.get("resources")
            if resource.type == _ADAPTER_TYPE:
                assert isinstance(nested, list) and nested, f"{path}: {resource.name}"
                for raw in cast("list[JSON]", nested):
                    child = cast("Mapping[str, JSON]", raw)
                    assert child["type"] in _NESTED_TYPES, (
                        f"{path}: {resource.name}: {child['type']}"
                    )
            else:
                assert nested is None, f"{path}: {resource.name} has nested resources"


def test_every_resource_keeps_its_metadata_description() -> None:
    """All 205 converted resources carry a non-empty metadata description."""
    described = 0
    for path in _documents():
        loaded = document.load(path)
        for resource in loaded.resources:
            description = resource.metadata.get("description")
            assert isinstance(description, str) and description.strip(), (
                f"{path}: {resource.name}"
            )
            described += 1
    assert described == sum(_EXPECTED_COUNTS.values()) == 205


def test_no_resource_properties_carry_value_type_or_untagged_registry_values() -> None:
    """No resource properties contain valueType and registry valueData is tagged."""
    for path in _documents():
        loaded = document.load(path)
        for name, kind, properties, _ in _resource_entries(loaded):
            assert not _has_key(properties, "valueType"), f"{path}: {name}"
            if kind != "Microsoft.Windows/Registry":
                continue
            value_data = properties.get("valueData")
            assert isinstance(value_data, Mapping), f"{path}: {name}"
            tagged = cast("Mapping[str, JSON]", value_data)
            assert len(tagged) == 1, f"{path}: {name}"
            assert next(iter(tagged)) in _REGISTRY_VALUE_TYPES, f"{path}: {name}"


def test_every_depends_on_entry_is_a_resource_id_reference() -> None:
    """Every dependsOn entry is a resourceId expression naming an existing resource."""
    checked = 0
    for path in _documents():
        loaded = document.load(path)
        entries = _resource_entries(loaded)
        types = {name: kind for name, kind, _, _ in entries}
        for name, _, _, depends_on in entries:
            for entry in depends_on:
                matched = _DEPENDS_ON_EXPRESSION.fullmatch(entry)
                assert matched is not None, f"{path}: {name}: {entry!r}"
                referenced_type, referenced_name = matched.group(1), matched.group(2)
                assert types.get(referenced_name) == referenced_type, (
                    f"{path}: {name}: {entry!r}"
                )
                checked += 1
    assert checked == 2


def test_the_same_documents_and_instance_counts_survive() -> None:
    """The 22 documents are present and keep their pre-conversion instance counts."""
    paths = _documents()
    relative = {path.relative_to(_WINDOWS).as_posix(): path for path in paths}
    assert len(paths) == 22
    assert set(relative) == set(_EXPECTED_COUNTS)
    for rel, expected in _EXPECTED_COUNTS.items():
        loaded = document.load(relative[rel])
        assert len(loaded.resources) == expected, rel
        assert (
            sum(_leaf_count(resource) for resource in loaded.resources) == expected
        ), rel


def test_no_document_under_src_declares_the_v0_2_dialect() -> None:
    """No YAML or JSON data file under ``src/`` contains either v0.2 schema marker.

    The scan covers ``configuration-schema/0.2`` and ``configurationVersion`` in
    ``*.yml``, ``*.yaml``, and ``*.json`` files. Matching the other v0.2 key names
    as raw text would false-positive on ordinary words and package properties; the
    loader rejects them structurally for every DSC document.
    """
    for path in sorted((_ROOT / "src").rglob("*")):
        if path.suffix not in {".yml", ".yaml", ".json"} or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for marker in _V0_2_MARKERS:
            assert marker not in text, f"{path}: {marker}"


def test_the_wallpaper_token_survives() -> None:
    """The active wallpaper token stays in the wallpaper document's value data."""
    path = _WINDOWS / "user" / "wallpaper.dsc.yml"
    text = path.read_text(encoding="utf-8")
    assert "__NUCLEUS_ACTIVE_WALLPAPER__" in text
    loaded = document.load(path)
    wallpaper = next(
        resource
        for resource in loaded.resources
        if resource.properties.get("valueName") == "Wallpaper"
    )
    assert dict(cast("Mapping[str, JSON]", wallpaper.properties["valueData"])) == {
        "String": "__NUCLEUS_ACTIVE_WALLPAPER__"
    }


def test_the_script_suppression_comment_stays_on_the_script_resource() -> None:
    """The suppression sits on the adapter and on the nested inline-script resource."""
    path = _WINDOWS / "user" / "wallpaper.dsc.yml"
    text = path.read_text(encoding="utf-8")
    chunks = text.split("\n  - name: ")
    script_chunks = [
        chunk for chunk in chunks if "type: PSDscResources/Script" in chunk
    ]
    assert len(script_chunks) == 1
    chunk = script_chunks[0]
    assert chunk.startswith("wallpaperRefresh\n")
    assert chunk.count("# check-suppress:embedded-content") == 2
    nested = chunk.split("        - name: wallpaperRefreshResource\n", 1)[1]
    assert "# check-suppress:embedded-content" in nested
    assert "GetScript: |" in chunk
    assert "TestScript: |" in chunk
    assert "SetScript: |" in chunk


def test_storage_sense_enables_temporary_cleanup_but_never_downloads() -> None:
    """Storage Sense cleans temporary files and leaves Downloads untouched."""
    path = _WINDOWS / "system" / "storage-sense.dsc.yml"
    loaded = document.load(path)
    values: dict[str, JSON] = {}
    for resource in loaded.resources:
        properties = resource.properties
        value_name = properties.get("valueName")
        value_data = properties.get("valueData")
        assert isinstance(value_name, str), resource.name
        assert isinstance(value_data, Mapping), resource.name
        values[value_name] = cast("Mapping[str, JSON]", value_data).get("DWord")
    assert values["AllowStorageSenseGlobal"] == 1
    assert values["AllowStorageSenseTemporaryFilesCleanup"] == 1
    assert values["ConfigStorageSenseGlobalCadence"] == 1
    assert values["ConfigStorageSenseDownloadsCleanupThreshold"] == 0
    assert values["ConfigStorageSenseRecycleBinCleanupThreshold"] == 30
    text = path.read_text(encoding="utf-8")
    assert (
        "https://learn.microsoft.com/en-us/windows/client-management/mdm/policy-csp-storage"
        in text
    )
    assert "Downloads" in text

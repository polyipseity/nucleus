"""Tests for the DSC v3 document loader."""

import pathlib

import pytest

from nucleus.dsc import document

"""Public API of this test module (empty)."""
__all__ = ()

"""A valid DSC v3 document with two resources."""
_VALID = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: cursor
    type: Microsoft.WinGet/Package
    properties:
      id: Anysphere.Cursor
      source: winget
  - name: second
    type: Microsoft.Windows/Registry
    properties: {}
    dependsOn:
      - cursor
"""

"""A root key line placed directly after ``$schema``."""
_ROOT_EXTRA = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
{extra}
resources:
  - name: package
    type: Microsoft.WinGet/Package
    properties: {{}}
"""

"""A resource key line placed inside the resource mapping."""
_RESOURCE_EXTRA = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: package
    type: Microsoft.WinGet/Package
    properties: {{}}
    {extra}
"""

"""A valid document carrying metadata, dependsOn, and an unmodeled key."""
_METADATA = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
metadata:
  Microsoft.DSC:
    securityContext: elevated
resources:
  - name: cursor
    type: Microsoft.WinGet/Package
    metadata:
      description: Keep this text verbatim.
    dependsOn:
      - "[resourceId('Microsoft.WinGet/Package', 'base')]"
    properties:
      id: Anysphere.Cursor
    condition: always
"""

"""A valid document with a nested resource list under an adapter."""
_NESTED = """\
$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json
resources:
  - name: env
    type: Microsoft.Windows/WindowsPowerShell
    properties:
      resources:
        - name: inner
          type: Microsoft.Windows.Environment/Variable
          properties:
            name: CC
"""


def _write(path: pathlib.Path, text: str) -> pathlib.Path:
    """Write ``text`` to ``path`` and return ``path``."""
    path.write_text(text, encoding="utf-8")
    return path


def test_a_valid_v3_document_loads(tmp_path: pathlib.Path) -> None:
    """The loader returns the declared schema and every resource in file order."""
    path = _write(tmp_path / "valid.dsc.yml", _VALID)
    loaded = document.load(path)
    assert loaded.schema == (
        "https://aka.ms/dsc/schemas/v3/bundled/config/document.json"
    )
    assert tuple(resource.name for resource in loaded.resources) == (
        "cursor",
        "second",
    )
    assert loaded.resources[0].type == "Microsoft.WinGet/Package"
    assert dict(loaded.resources[0].properties) == {
        "id": "Anysphere.Cursor",
        "source": "winget",
    }
    assert dict(loaded.resources[1].properties) == {}
    assert loaded.resources[1].depends_on == ("cursor",)


def test_a_resource_without_properties_loads_with_an_empty_mapping(
    tmp_path: pathlib.Path,
) -> None:
    """``properties`` is optional and absent means an empty mapping."""
    path = _write(
        tmp_path / "no-properties.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n  - name: package\n    type: Microsoft.WinGet/Package\n",
    )
    loaded = document.load(path)
    resource = loaded.resources[0]
    assert dict(resource.properties) == {}
    assert dict(resource.metadata) == {}
    assert resource.depends_on == ()
    assert dict(resource.extra) == {}


def test_a_non_mapping_properties_is_rejected(tmp_path: pathlib.Path) -> None:
    """A present ``properties`` must still be a mapping."""
    path = _write(
        tmp_path / "bad-properties.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n  - name: package\n"
        "    type: Microsoft.WinGet/Package\n    properties: []\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert f"{path}:5:" in str(caught.value)
    assert "properties" in str(caught.value)
    assert "mapping" in str(caught.value)


def test_metadata_depends_on_and_extra_keys_are_exposed(
    tmp_path: pathlib.Path,
) -> None:
    """Resource metadata and dependsOn are typed fields, and other keys are kept."""
    path = _write(tmp_path / "metadata.dsc.yml", _METADATA)
    loaded = document.load(path)
    assert dict(loaded.extra) == {
        "metadata": {"Microsoft.DSC": {"securityContext": "elevated"}}
    }
    resource = loaded.resources[0]
    assert dict(resource.metadata) == {"description": "Keep this text verbatim."}
    assert resource.depends_on == ("[resourceId('Microsoft.WinGet/Package', 'base')]",)
    assert dict(resource.extra) == {"condition": "always"}


def test_any_schema_uri_string_is_accepted(tmp_path: pathlib.Path) -> None:
    """The loader accepts the schema URI as written and does not enforce an enum."""
    schema = (
        "https://raw.githubusercontent.com/PowerShell/DSC/main/schemas/2023/08/"
        "config/document.json"
    )
    path = _write(
        tmp_path / "schema-uri.dsc.yml",
        f"$schema: {schema}\n"
        "resources:\n  - name: package\n    type: Microsoft.WinGet/Package\n",
    )
    assert document.load(path).schema == schema


def test_nested_resources_are_validated(tmp_path: pathlib.Path) -> None:
    """A WindowsPowerShell adapter document with nested resources loads."""
    path = _write(tmp_path / "nested.dsc.yml", _NESTED)
    loaded = document.load(path)
    assert len(loaded.resources) == 1
    assert loaded.resources[0].name == "env"
    assert loaded.resources[0].type == "Microsoft.Windows/WindowsPowerShell"


def test_a_nested_v0_2_key_is_rejected(tmp_path: pathlib.Path) -> None:
    """A v0.2 key inside a nested resource names its line and nested path."""
    path = _write(
        tmp_path / "nested-v0-2.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n"
        "  - name: env\n"
        "    type: Microsoft.Windows/WindowsPowerShell\n"
        "    properties:\n"
        "      resources:\n"
        "        - name: inner\n"
        "          type: Microsoft.Windows.Environment/Variable\n"
        "          settings: {}\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:9:" in message
    assert "resources[0].properties.resources[0]" in message
    assert "settings" in message


def test_a_nested_resource_missing_name_is_rejected(tmp_path: pathlib.Path) -> None:
    """A nested resource must carry ``name`` and its path is reported."""
    path = _write(
        tmp_path / "nested-no-name.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n"
        "  - name: env\n"
        "    type: Microsoft.Windows/WindowsPowerShell\n"
        "    properties:\n"
        "      resources:\n"
        "        - type: Microsoft.Windows.Environment/Variable\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:7:" in message
    assert "resources[0].properties.resources[0]" in message
    assert "name" in message


def test_duplicate_resource_names_are_rejected(tmp_path: pathlib.Path) -> None:
    """Two resources in the same document cannot share a name."""
    path = _write(
        tmp_path / "duplicate.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n"
        "  - name: same\n"
        "    type: Microsoft.WinGet/Package\n"
        "  - name: same\n"
        "    type: Microsoft.WinGet/Package\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:5:" in message
    assert "duplicate resource name 'same'" in message
    assert "resources[0]" in message


def test_duplicate_resource_names_across_nested_lists_are_rejected(
    tmp_path: pathlib.Path,
) -> None:
    """A nested resource cannot reuse a name declared elsewhere in the document."""
    path = _write(
        tmp_path / "duplicate-nested.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n"
        "  - name: same\n"
        "    type: Microsoft.Windows/WindowsPowerShell\n"
        "    properties:\n"
        "      resources:\n"
        "        - name: same\n"
        "          type: Microsoft.Windows.Environment/Variable\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:7:" in message
    assert "duplicate resource name 'same'" in message
    assert "resources[0].properties.resources[0]" in message


@pytest.mark.parametrize(
    "extra",
    [
        "properties: {}",
        "configurationVersion: 0.2.0",
        "resource: Microsoft.WinGet/Package",
        "id: package",
        "settings: {}",
        "directives: {}",
    ],
)
def test_each_v0_2_root_key_is_rejected(tmp_path: pathlib.Path, extra: str) -> None:
    """Every v0.2 key at the root fails with the file and its line."""
    path = _write(tmp_path / "bad-root.dsc.yml", _ROOT_EXTRA.format(extra=extra))
    key = extra.split(":", 1)[0]
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:2:" in message
    assert key in message


def test_the_directives_hint_points_at_metadata_description(
    tmp_path: pathlib.Path,
) -> None:
    """The v0.2 directives hint names metadata.description, not the identifier."""
    path = _write(
        tmp_path / "directives.dsc.yml", _ROOT_EXTRA.format(extra="directives: {}")
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert "metadata.description" in str(caught.value)


@pytest.mark.parametrize(
    "extra",
    [
        "resource: Microsoft.WinGet/Package",
        "id: package",
        "settings: {}",
        "directives: {}",
        "configurationVersion: 0.2.0",
    ],
)
def test_each_v0_2_resource_key_is_rejected(tmp_path: pathlib.Path, extra: str) -> None:
    """Every v0.2 key in a resource fails with the file and its line."""
    path = _write(
        tmp_path / "bad-resource.dsc.yml", _RESOURCE_EXTRA.format(extra=extra)
    )
    key = extra.split(":", 1)[0]
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:6:" in message
    assert key in message


def test_a_missing_schema_is_rejected(tmp_path: pathlib.Path) -> None:
    """A document without ``$schema`` names the file and line."""
    path = _write(
        tmp_path / "no-schema.dsc.yml",
        "resources:\n  - name: package\n    type: Microsoft.WinGet/Package\n"
        "    properties: {}\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert f"{path}:1:" in str(caught.value)
    assert "$schema" in str(caught.value)


def test_missing_resources_is_rejected(tmp_path: pathlib.Path) -> None:
    """A document without ``resources`` names the file and line."""
    path = _write(
        tmp_path / "no-resources.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert f"{path}:1:" in str(caught.value)
    assert "resources" in str(caught.value)


def test_a_resource_missing_name_is_rejected(tmp_path: pathlib.Path) -> None:
    """A resource must carry ``name``; the error names its line."""
    path = _write(
        tmp_path / "no-name.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n"
        "resources:\n  - type: Microsoft.WinGet/Package\n    properties: {}\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert f"{path}:3:" in str(caught.value)
    assert "name" in str(caught.value)


def test_malformed_yaml_names_the_file_and_line(tmp_path: pathlib.Path) -> None:
    """A YAML syntax error is reported with its computed file and line."""
    path = _write(tmp_path / "broken.dsc.yml", "$schema: [\n")
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    assert f"{path}:2:" in str(caught.value)


def test_non_json_yaml_names_the_file_and_line(tmp_path: pathlib.Path) -> None:
    """A non-string key is reported with its file and computed line."""
    path = _write(
        tmp_path / "non-json.dsc.yml",
        "$schema: https://aka.ms/dsc/schemas/v3/bundled/config/document.json\n1: a\n",
    )
    with pytest.raises(document.DocumentError) as caught:
        document.load(path)
    message = str(caught.value)
    assert f"{path}:2:" in message
    assert "mapping key is not a string" in message

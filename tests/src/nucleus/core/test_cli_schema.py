"""Tests for deterministic ``CommandSpec`` serialization and the legacy loader."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from nucleus.core import cli_schema, jsonio
from nucleus.core.cli import CommandSpec, Option, Positional, Subcommand
from nucleus.core.jsonio import JSON

"""Public API of this test module (empty)."""
__all__ = ()


def _object(value: JSON) -> Mapping[str, JSON]:
    """Return a JSON object mapping or raise when the value is not one."""
    if not isinstance(value, Mapping):
        raise TypeError("expected a JSON object")
    # WHY: narrowing the recursive `JSON` alias drops the key and value types
    # of its `Mapping` member, so restore what `isinstance` just proved.
    return cast("Mapping[str, JSON]", value)


def _array(value: JSON) -> Sequence[JSON]:
    """Return a JSON array sequence or raise when the value is not a list."""
    if not isinstance(value, list):
        raise TypeError("expected a JSON array")
    # WHY: ``isinstance`` against ``list`` keeps the element type unknown,
    # because the ``Sequence`` member of `JSON` says nothing about list items.
    return cast("Sequence[JSON]", value)


def _specs() -> tuple[CommandSpec, ...]:
    """Return a sample command tree covering options, subcommands, and positionals."""
    return (
        CommandSpec(
            name="demo",
            summary="Demo command.",
            description="Demo command.",
            options=(
                Option(
                    long="--scope",
                    short="-s",
                    dest="scope",
                    takes_value=True,
                    choices=("user", "system"),
                    help="Log root.",
                    metavar="SCOPE",
                    value_type="enum",
                    value_source="profiles",
                    platforms=("posix",),
                ),
                Option(
                    long="--internal",
                    short=None,
                    dest="internal",
                    takes_value=False,
                    help="Internal.",
                    hidden=True,
                ),
                Option(
                    long="--help",
                    short="-h",
                    dest="help",
                    takes_value=False,
                    help="Show help.",
                ),
            ),
            subcommands=(
                Subcommand(
                    name="run",
                    summary="Run the demo.",
                    handler="demo:run",
                    options=(
                        Option(
                            long="--flag",
                            short=None,
                            dest="flag",
                            takes_value=False,
                            help="Flag.",
                        ),
                    ),
                    positionals=(
                        Positional(
                            name="file",
                            help="Input file.",
                            required=True,
                            variadic=True,
                            choices=("a", "b"),
                            value_source="profiles",
                        ),
                    ),
                ),
            ),
        ),
    )


def test_completion_document_serializes_options_subcommands_and_positionals() -> None:
    """The document mirrors the schema shape and omits hidden options."""
    document = cli_schema.completion_document(_specs())
    assert document["$schema"] == "./nucleus-cli-spec.schema.json"
    apps = _array(document["apps"])
    app = _object(apps[0])
    assert app["name"] == "demo"
    assert app["summary"] == "Demo command."
    flags = _array(app["globalFlags"])
    flag_nodes = [_object(flag) for flag in flags]
    assert [flag["long"] for flag in flag_nodes] == ["--scope", "--help"]
    scope = flag_nodes[0]
    assert scope["short"] == "-s"
    assert scope["takesValue"] is True
    assert scope["valueType"] == "enum"
    assert scope["choices"] == ["user", "system"]
    assert scope["valueSource"] == "profiles"
    assert scope["platforms"] == ["posix"]
    subcommands = _array(app["subcommands"])
    run = _object(subcommands[0])
    assert run["name"] == "run"
    assert run["description"] == "Run the demo."
    run_flags = [_object(flag) for flag in _array(run["flags"])]
    assert run_flags[0]["long"] == "--flag"
    positionals = _array(run["positionals"])
    positional = _object(positionals[0])
    assert positional["name"] == "file"
    assert positional["required"] is True
    assert positional["variadic"] is True
    assert positional["choices"] == ["a", "b"]
    assert positional["valueSource"] == "profiles"


def test_completion_document_merges_same_name_specs_by_platform() -> None:
    """Duplicate command specs merge flags and subcommands with platform scope."""
    posix = _specs()[0]
    windows = CommandSpec(
        name="demo",
        summary="Demo command.",
        description="Demo command.",
        options=(
            Option(
                long="--help",
                short="-h",
                dest="help",
                takes_value=False,
                help="Show help.",
            ),
            Option(
                long="--windows-only",
                short=None,
                dest="windows_only",
                takes_value=False,
                help="Windows only.",
                platforms=("windows",),
            ),
        ),
        subcommands=(
            Subcommand(
                name="run",
                summary="Run the demo.",
                handler="demo:run",
                options=(
                    Option(
                        long="--flag",
                        short=None,
                        dest="flag",
                        takes_value=False,
                        help="Flag.",
                    ),
                    Option(
                        long="--win-run",
                        short=None,
                        dest="win_run",
                        takes_value=False,
                        help="Windows run.",
                        platforms=("windows",),
                    ),
                ),
            ),
        ),
    )
    document = cli_schema.completion_document((posix, windows))
    apps = _array(document["apps"])
    assert len(apps) == 1
    app = _object(apps[0])
    flags = {
        str(_object(flag)["long"]): _object(flag) for flag in _array(app["globalFlags"])
    }
    assert set(flags) == {"--scope", "--help", "--windows-only"}
    assert flags["--scope"]["platforms"] == ["posix"]
    assert "platforms" not in flags["--help"]
    assert flags["--windows-only"]["platforms"] == ["windows"]
    run = _object(_array(app["subcommands"])[0])
    run_flags = {
        str(_object(flag)["long"]): _object(flag) for flag in _array(run["flags"])
    }
    assert set(run_flags) == {"--flag", "--win-run"}
    assert "platforms" not in run_flags["--flag"]
    assert run_flags["--win-run"]["platforms"] == ["windows"]


def test_completion_text_is_byte_stable_and_uses_sorted_keys() -> None:
    """Serialization is deterministic, newline-terminated, and key-sorted."""
    specs = _specs()
    first = cli_schema.completion_text(specs)
    second = cli_schema.completion_text(specs)
    assert first == second
    assert first == jsonio.dumps(cli_schema.completion_document(specs))
    assert first.endswith("\n")
    assert first.index('"globalFlags"') < first.index('"name"')
    assert first.index('"name"') < first.index('"subcommands"')
    assert first.index('"subcommands"') < first.index('"summary"')


"""Schema reference used by the loader test documents."""
_SCHEMA = "./nucleus-cli-spec.schema.json"


def _valid_flag() -> dict[str, JSON]:
    """Return one valid schema-required global flag object."""
    return {
        "long": "--scope",
        "short": "-s",
        "takesValue": True,
        "valueType": "enum",
        "choices": ["user", "system"],
        "valueSource": "profiles",
        "platforms": ["posix"],
        "description": "Log root.",
    }


def _valid_internal_flag() -> dict[str, JSON]:
    """Return one valid boolean flag object."""
    return {
        "long": "--internal",
        "takesValue": False,
        "description": "Hidden.",
    }


def _valid_positional() -> dict[str, JSON]:
    """Return one valid positional object."""
    return {
        "name": "file",
        "description": "Input file.",
        "required": True,
        "variadic": True,
        "choices": ["a", "b"],
        "valueSource": "profiles",
    }


def _valid_subcommand() -> dict[str, JSON]:
    """Return one valid subcommand object with required arrays."""
    return {
        "name": "run",
        "description": "Run the demo.",
        "flags": [
            {
                "long": "--flag",
                "takesValue": False,
                "description": "Flag.",
            },
        ],
        "positionals": [_valid_positional()],
        "subcommands": [],
    }


def _valid_app() -> dict[str, JSON]:
    """Return one valid app object with required fields."""
    return {
        "name": "demo",
        "summary": "Demo command.",
        "globalFlags": [_valid_flag(), _valid_internal_flag()],
        "subcommands": [_valid_subcommand()],
    }


def _valid_document() -> dict[str, JSON]:
    """Return one complete valid schema-shaped loader document."""
    return {"$schema": _SCHEMA, "apps": [_valid_app()]}


def _write_document(tmp_path: Path, document: dict[str, JSON]) -> Path:
    """Write ``document`` as the loader input and return its path."""
    source = tmp_path / "spec.json"
    source.write_text(jsonio.dumps(document), encoding="utf-8")
    return source


def _with_app(app: dict[str, JSON]) -> dict[str, JSON]:
    """Return a valid root document carrying ``app``."""
    return {"$schema": _SCHEMA, "apps": [app]}


def test_legacy_loader_materializes_command_specs(tmp_path: Path) -> None:
    """The temporary legacy loader turns JSON entries into ``CommandSpec`` objects."""
    source = _write_document(tmp_path, _valid_document())
    specs = cli_schema.load_legacy_specs(source)
    assert len(specs) == 1
    spec = specs[0]
    assert spec.name == "demo"
    assert spec.summary == "Demo command."
    assert spec.options[0].choices == ("user", "system")
    assert spec.options[0].value_type == "enum"
    assert spec.options[0].value_source == "profiles"
    assert spec.options[0].platforms == ("posix",)
    assert spec.options[0].metavar is None
    assert spec.options[1].hidden is False
    subcommand = spec.subcommands[0]
    assert subcommand.name == "run"
    assert subcommand.handler == "demo:run"
    assert subcommand.options[0].long == "--flag"
    assert subcommand.positionals[0].required is True
    assert subcommand.positionals[0].variadic is True


def test_legacy_loader_requires_the_schema_reference(tmp_path: Path) -> None:
    """A missing ``$schema`` field is rejected instead of silently ignored."""
    document = _valid_document()
    document.pop("$schema")
    source = _write_document(tmp_path, document)
    with pytest.raises(ValueError) as caught:
        cli_schema.load_legacy_specs(source)
    message = str(caught.value)
    assert "spec.json" in message
    assert "missing required field" in message
    assert "$schema" in message


@pytest.mark.parametrize("field", ("summary", "globalFlags", "subcommands"))
def test_legacy_loader_requires_app_fields(tmp_path: Path, field: str) -> None:
    """The app fields required by the schema are never silently defaulted."""
    app = _valid_app()
    del app[field]
    source = _write_document(tmp_path, _with_app(app))
    with pytest.raises(ValueError) as caught:
        cli_schema.load_legacy_specs(source)
    message = str(caught.value)
    assert "spec.json" in message
    assert "missing required field" in message
    assert field in message


@pytest.mark.parametrize("field", ("name", "flags", "positionals"))
def test_legacy_loader_requires_subcommand_fields(tmp_path: Path, field: str) -> None:
    """Subcommand name, flags, and positionals are required by the schema."""
    subcommand = _valid_subcommand()
    del subcommand[field]
    app = _valid_app()
    app["subcommands"] = [subcommand]
    source = _write_document(tmp_path, _with_app(app))
    with pytest.raises(ValueError) as caught:
        cli_schema.load_legacy_specs(source)
    message = str(caught.value)
    assert "spec.json" in message
    assert "missing required field" in message
    assert field in message


@pytest.mark.parametrize("field", ("long", "takesValue", "valueType"))
def test_legacy_loader_requires_flag_fields(tmp_path: Path, field: str) -> None:
    """Flag long, takesValue, and conditional valueType are required."""
    flag = _valid_flag()
    del flag[field]
    app = _valid_app()
    app["globalFlags"] = [flag]
    source = _write_document(tmp_path, _with_app(app))
    with pytest.raises(ValueError) as caught:
        cli_schema.load_legacy_specs(source)
    message = str(caught.value)
    assert "spec.json" in message
    assert "missing required field" in message
    assert field in message


def test_legacy_loader_requires_positional_name(tmp_path: Path) -> None:
    """A positional object without its schema-required name is rejected."""
    positional = _valid_positional()
    del positional["name"]
    subcommand = _valid_subcommand()
    subcommand["positionals"] = [positional]
    app = _valid_app()
    app["subcommands"] = [subcommand]
    source = _write_document(tmp_path, _with_app(app))
    with pytest.raises(ValueError) as caught:
        cli_schema.load_legacy_specs(source)
    message = str(caught.value)
    assert "spec.json" in message
    assert "missing required field" in message
    assert "name" in message


def test_legacy_loader_rejects_wrong_required_field_types(tmp_path: Path) -> None:
    """Wrong types for schema fields raise named field errors."""
    cases: list[tuple[dict[str, JSON], str]] = []
    summary_app = _valid_app()
    summary_app["summary"] = 5
    cases.append((_with_app(summary_app), "summary"))
    flags_app = _valid_app()
    flags_app["globalFlags"] = "not-a-list"
    cases.append((_with_app(flags_app), "globalFlags"))
    subcommand = _valid_subcommand()
    subcommand["flags"] = "not-a-list"
    sub_app = _valid_app()
    sub_app["subcommands"] = [subcommand]
    cases.append((_with_app(sub_app), "flags"))
    flag = _valid_flag()
    flag["takesValue"] = "yes"
    flag_app = _valid_app()
    flag_app["globalFlags"] = [flag]
    cases.append((_with_app(flag_app), "takesValue"))
    schema_document = _valid_document()
    schema_document["$schema"] = 5
    cases.append((schema_document, "$schema"))
    for document, field in cases:
        source = _write_document(tmp_path, document)
        with pytest.raises(ValueError) as caught:
            cli_schema.load_legacy_specs(source)
        message = str(caught.value)
        assert "spec.json" in message
        assert "must be a" in message
        assert field in message


def test_legacy_loader_rejects_missing_and_malformed_sources(tmp_path: Path) -> None:
    """Loader structural errors name the source and the malformed field."""
    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="nucleus CLI spec not found"):
        cli_schema.load_legacy_specs(missing)
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        cli_schema.load_legacy_specs(invalid)
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(
        jsonio.dumps({"apps": [{"name": "demo"}, {"name": "demo"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate app name 'demo'"):
        cli_schema.load_legacy_specs(duplicate)

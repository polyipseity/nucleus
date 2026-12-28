"""Tests for deterministic ``CommandSpec`` serialization and the legacy loader."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from nucleus.core import cli_schema, jsonio
from nucleus.core.cli import ROOT_OPTIONS, CommandSpec, Option, Positional, Subcommand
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


def test_completion_document_serializes_repeatable_flag_metadata() -> None:
    """Repeatable flags carry the schema's repeatable marker."""
    spec = CommandSpec(
        name="demo",
        summary="Demo command.",
        description="Demo command.",
        options=(
            Option(
                long="--tag",
                short=None,
                dest="tag",
                takes_value=True,
                repeatable=True,
                help="Tag.",
            ),
            Option(
                long="--flag",
                short=None,
                dest="flag",
                takes_value=False,
                help="Flag.",
            ),
        ),
    )
    document = cli_schema.completion_document((spec,))
    app = _object(_array(document["apps"])[0])
    flags = {
        str(_object(flag)["long"]): _object(flag) for flag in _array(app["globalFlags"])
    }
    assert flags["--tag"]["repeatable"] is True
    assert "repeatable" not in flags["--flag"]


def test_completion_document_serializes_root_options() -> None:
    """The top-level document carries rootFlags from the shared root declaration."""
    document = cli_schema.completion_document(_specs())
    root_flags = [_object(flag) for flag in _array(document["rootFlags"])]
    assert [flag["long"] for flag in root_flags] == [
        option.long for option in ROOT_OPTIONS
    ]
    assert root_flags[0]["takesValue"] is False
    assert root_flags[0]["description"] == ROOT_OPTIONS[0].help
    assert "rootFlags" in jsonio.dumps(document)

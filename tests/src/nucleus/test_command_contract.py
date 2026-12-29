"""Shared CLI contract tests for every ``CommandSpec`` entry point."""

import importlib
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from nucleus import Invocation
from nucleus.core.cli import CommandSpec, Subcommand, render_help
from nucleus_check.completions import generate

"""Public API of this test module (empty)."""
__all__ = ()

"""Repository root resolved from this mirrored test path."""
_REPO_ROOT = Path(__file__).resolve().parents[3]

"""Committed completion specification path."""
_SPEC = Path("src/nucleus_check/completions/nucleus-cli-spec.json")

"""Every command registered under the ``nucleus.commands`` entry point."""
_COMMANDS = (
    "ai",
    "apply",
    "bootstrap",
    "check",
    "cloud",
    "config",
    "gc",
    "logs",
    "packages",
    "svc",
    "test",
    "update",
    "utils",
    "vm",
)


def _specs() -> Iterator[tuple[ModuleType, CommandSpec]]:
    """Yield each command module with its declared specification."""
    for name in _COMMANDS:
        module = importlib.import_module(f"nucleus_{name}")
        spec = module.COMMAND_SPEC
        assert isinstance(spec, CommandSpec)
        yield module, spec


def _paths(spec: CommandSpec) -> Iterator[tuple[str, ...]]:
    """Yield the command path of every visible node in one specification."""
    yield ()

    def walk(
        subcommands: tuple[Subcommand, ...], prefix: tuple[str, ...]
    ) -> Iterator[tuple[str, ...]]:
        """Yield nested visible command paths below ``prefix``."""
        for subcommand in subcommands:
            if subcommand.hidden:
                continue
            path = (*prefix, subcommand.name)
            yield path
            yield from walk(subcommand.subcommands, path)

    yield from walk(spec.subcommands, ())


@pytest.mark.parametrize(
    ("module_name", "spec_name"),
    tuple((module.__name__, spec.name) for module, spec in _specs()),
)
def test_every_command_spec_has_help_and_error_contract(
    module_name: str,
    spec_name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every visible help path exits zero on stdout and unknown options exit two."""
    del spec_name
    module = importlib.import_module(module_name)
    spec = module.COMMAND_SPEC
    for path in _paths(spec):
        code = module.main(Invocation("command", (*path, "--help"), frozenset(), {}))
        captured = capsys.readouterr()
        assert code == 0, (module_name, path, captured.err)
        assert captured.out.startswith("usage: nucleus "), (module_name, path)
        assert captured.err == "", (module_name, path, captured.err)
    code = module.main(Invocation("command", ("--not-a-real-option",), frozenset(), {}))
    captured = capsys.readouterr()
    assert code == 2, (module_name, captured.out, captured.err)
    assert captured.out == ""
    assert captured.err.startswith(f"{spec.name}: error: "), (module_name, captured.err)
    assert "usage: nucleus " in captured.err, (module_name, captured.err)


"""Every command whose bare invocation must render its root help."""
_HELP_WHEN_BARE = tuple(
    module.__name__ for module, spec in _specs() if spec.default_action is None
)


def test_command_contract_covers_commands_without_default_action() -> None:
    """At least one command keeps the bare-invocation help contract under test."""
    assert _HELP_WHEN_BARE


@pytest.mark.parametrize("module_name", _HELP_WHEN_BARE)
def test_command_without_default_action_shows_help_when_bare(
    module_name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A command with no default action renders its root help instead of running."""
    module = importlib.import_module(module_name)
    spec = module.COMMAND_SPEC
    code = module.main(Invocation("command", (), frozenset(), {}))
    captured = capsys.readouterr()
    assert code == 0, (module_name, captured.err)
    assert captured.out.startswith(f"usage: nucleus {spec.name} "), (
        module_name,
        captured.out,
    )
    assert captured.err == ""


def _node(spec: CommandSpec, path: tuple[str, ...]) -> CommandSpec | Subcommand:
    """Return the specification node at ``path``."""
    node: CommandSpec | Subcommand = spec
    for part in path:
        match = next(child for child in node.subcommands if child.name == part)
        node = match
    return node


def _nodes(spec: CommandSpec) -> Iterator[CommandSpec | Subcommand]:
    """Yield the root and every visible descendant node."""
    yield spec

    def walk(subcommands: tuple[Subcommand, ...]) -> Iterator[CommandSpec | Subcommand]:
        """Yield visible subcommands recursively."""
        for subcommand in subcommands:
            if subcommand.hidden:
                continue
            yield subcommand
            yield from walk(subcommand.subcommands)

    yield from walk(spec.subcommands)


@pytest.mark.parametrize(
    ("module_name", "spec_name"),
    tuple((module.__name__, spec.name) for module, spec in _specs()),
)
def test_every_help_path_keeps_option_spelling_and_section_order(
    module_name: str, spec_name: str
) -> None:
    """Help spells declared options and puts commands before options."""
    del spec_name
    module = importlib.import_module(module_name)
    spec = module.COMMAND_SPEC
    for path in _paths(spec):
        text = render_help(spec, command=path)
        lines = text.splitlines()
        if "commands:" in lines and "options:" in lines:
            assert lines.index("commands:") < lines.index("options:")
        node = _node(spec, path)
        option_start = lines.index("options:")
        option_lines = [
            line.strip() for line in lines[option_start + 1 :] if line.strip()
        ]
        for line in option_lines:
            assert re.match(
                r"^(?:-[A-Za-z0-9], )?--[a-z0-9][a-z0-9-]*(?:\s|$)", line
            ), (module_name, path, line)
            assert "=" not in line.split()[0], (module_name, path, line)
        for option in node.options:
            if option.hidden or option.long == "--help":
                continue
            assert option.long in text, (module_name, path, option.long)
            if option.short is not None:
                assert f"{option.short}, {option.long}" in text, (
                    module_name,
                    path,
                    option.long,
                )
        assert "-h, --help" in text, (module_name, path)


@pytest.mark.parametrize(
    ("module_name", "spec_name"),
    tuple((module.__name__, spec.name) for module, spec in _specs()),
)
def test_every_spec_has_no_duplicate_long_option_names(
    module_name: str, spec_name: str
) -> None:
    """No command node declares the same long option name twice."""
    del spec_name
    module = importlib.import_module(module_name)
    spec = module.COMMAND_SPEC
    for node in _nodes(spec):
        longs = [option.long for option in node.options]
        assert len(longs) == len(set(longs)), (module_name, node, longs)


def test_committed_completion_json_matches_every_live_spec() -> None:
    """The committed completion JSON is fresh and covers every live specification."""
    committed = (_REPO_ROOT / _SPEC).read_text(encoding="utf-8")
    assert generate.render_spec(_REPO_ROOT) == committed
    document = generate.live_specs(_REPO_ROOT)
    live_names = {spec.name for spec in document}
    registered = {spec.name for _, spec in _specs()}
    assert live_names == registered
    assert '"name": "apply"' in committed

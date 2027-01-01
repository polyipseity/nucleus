"""Behavioural tests for the ``nucleus`` entry point and its dispatch."""

import importlib
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from types import ModuleType
from typing import cast

import pytest

from nucleus import Invocation, main
from nucleus.core import cli as core_cli
from nucleus.core import sudo
from nucleus.core.cli import CommandSpec, Option, Subcommand
from nucleus_update import cli as update_cli

"""Public API of this test module (empty)."""
__all__ = ()

"""The heading that opens the command list in ``--help``."""
_COMMAND_HEADING = "commands:"

"""The heading that opens the flag list in ``--help``."""
_FLAG_HEADING = "options:"


"""The installed command entry points."""
_REAL_ENTRY_POINTS = tuple(metadata.entry_points(group="nucleus.commands"))


def _live_specs() -> dict[str, CommandSpec]:
    """Return the installed command specs keyed by entry-point name."""
    specs: dict[str, CommandSpec] = {}
    for point in _REAL_ENTRY_POINTS:
        module = importlib.import_module(point.value.split(":")[0])
        spec = getattr(module, "COMMAND_SPEC", None)
        assert isinstance(spec, CommandSpec)
        specs[point.name] = spec
    return specs


def _fake_spec() -> CommandSpec:
    """Return one recorder spec covering every top-level option these tests use."""
    return CommandSpec(
        name="fake",
        summary="Fake command.",
        description="Fake command.",
        options=(
            Option(
                long="--json",
                short=None,
                dest="json",
                takes_value=False,
                help="Emit JSON",
            ),
            Option(
                long="--scope",
                short=None,
                dest="scope",
                takes_value=True,
                help="Choose a scope.",
                choices=("user", "system"),
            ),
            Option(
                long="--quiet",
                short="-q",
                dest="quiet",
                takes_value=False,
                help="Stay quiet.",
            ),
            Option(
                long="--accelerator",
                short=None,
                dest="accelerator",
                takes_value=True,
                help="Pick an accelerator.",
                choices=("hvf", "kvm", "tcg", "whpx"),
            ),
            Option(
                long="--log-compress",
                short=None,
                dest="log-compress",
                takes_value=True,
                help="Pick compression.",
                choices=("true", "false"),
            ),
            Option(
                long="--windows-iso-source",
                short=None,
                dest="windows-iso-source",
                takes_value=True,
                help="Pick a source.",
                choices=("auto", "url", "mido"),
            ),
        ),
    )


@pytest.fixture(autouse=True)
def plain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable colour so the F1 assertions read the plain line."""
    monkeypatch.setenv("NO_COLOR", "1")


@dataclass(slots=True)
class _Recorder:
    """The fake command every entry point in these tests points at."""

    invocations: list[Invocation] = field(default_factory=list)
    exit_code: int = 0
    noninteractive: list[str | None] = field(default_factory=list)

    def handle(self, invocation: Invocation) -> int:
        """Record ``invocation`` and return the configured exit code."""
        self.invocations.append(invocation)
        self.noninteractive.append(os.environ.get(sudo.NONINTERACTIVE_ENV))
        return self.exit_code


@dataclass(frozen=True, slots=True)
class _EntryPoint:
    """A stand-in for ``importlib.metadata.EntryPoint`` naming what it loads."""

    name: str
    target: ModuleType | int | None = None
    failure: Exception | None = None

    def load(self) -> ModuleType | int | None:
        """Return what the real entry point would have loaded, or raise ``failure``."""
        if self.failure is not None:
            raise self.failure
        return self.target


def _module(handler: Callable[[Invocation], int]) -> ModuleType:
    """Return a module exposing ``handler`` as ``main``, as dispatch requires."""
    module = ModuleType("nucleus_fake")
    vars(module)["main"] = handler
    vars(module)["COMMAND_SPEC"] = _fake_spec()
    return module


def _install(monkeypatch: pytest.MonkeyPatch, points: Sequence[_EntryPoint]) -> None:
    """Serve ``points`` as the ``nucleus.commands`` entry-point group."""

    def entry_points(*, group: str) -> tuple[_EntryPoint, ...]:
        """Return the fake group, asserting dispatch asked for the right one."""
        assert group == "nucleus.commands"
        return tuple(points)

    monkeypatch.setattr(metadata, "entry_points", entry_points)


def _install_modules(
    monkeypatch: pytest.MonkeyPatch,
    modules: Mapping[str, ModuleType | Exception],
) -> None:
    """Serve ``modules`` as the import boundary static dispatch calls."""
    real_import = importlib.import_module

    def import_module(name: str) -> ModuleType:
        """Return the scripted module, raise the scripted error, or import for real."""
        target = modules.get(name)
        if target is None:
            return real_import(name)
        if isinstance(target, Exception):
            raise target
        return target

    monkeypatch.setattr(importlib, "import_module", import_module)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Point every public command at one recorder."""
    record = _Recorder()
    module = _module(record.handle)
    specs = _live_specs()
    _install(
        monkeypatch,
        tuple(_EntryPoint(name=name, target=module) for name in sorted(specs)),
    )
    return record


@pytest.fixture
def live_recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Point the commands involved in root option tests at one recorder."""
    record = _Recorder()
    specs = _live_specs()
    points: list[_EntryPoint] = []
    for name in ("apply", "svc", "logs"):
        module = ModuleType(f"nucleus_{name}")
        vars(module)["main"] = record.handle
        vars(module)["COMMAND_SPEC"] = specs[name]
        points.append(_EntryPoint(name=name, target=module))
    _install(monkeypatch, tuple(points))
    return record


def _block(text: str, heading: str) -> tuple[str, ...]:
    """Return the non-empty lines that directly follow ``heading`` in ``text``."""
    lines = text.splitlines()
    start = lines.index(heading) + 1
    block: list[str] = []
    for line in lines[start:]:
        if not line.strip():
            break
        block.append(line)
    return tuple(block)


def test_declared_flag_parses(recorder: _Recorder) -> None:
    """A flag the command declares reaches it, and dispatch returns 0."""
    assert main(["--json", "ai"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="ai",
            args=(),
            flags=frozenset({"json"}),
            values={},
            prefix=(("json", True),),
        )
    ]


def test_flag_value_is_consumed(recorder: _Recorder) -> None:
    """A value-taking pre-command option stays out of flags and carries its value."""
    assert main(["--scope", "user", "logs"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="logs",
            args=(),
            flags=frozenset(),
            values={"scope": "user"},
            prefix=(("scope", "user"),),
        )
    ]


def test_values_holds_no_boolean_flag(recorder: _Recorder) -> None:
    """A boolean flag is a member of ``flags`` and absent from ``values``."""
    assert main(["--quiet", "test"]) == 0
    invocation = recorder.invocations[0]
    assert invocation.flags == frozenset({"quiet"})
    assert invocation.values == {}


def test_values_is_immutable(recorder: _Recorder) -> None:
    """The value map cannot be changed after the parse."""
    assert main(["--scope", "user", "logs"]) == 0
    # WHY: the cast reaches the mutation the type system forbids, which is how
    # this test proves the runtime guard behind the declared type.
    values = cast("dict[str, str]", recorder.invocations[0].values)
    with pytest.raises(TypeError):
        values["scope"] = "system"


def test_short_flag_parses(recorder: _Recorder) -> None:
    """A single-letter name resolves to the long flag it stands for."""
    assert main(["-q", "test"]) == 0
    assert recorder.invocations[0].flags == frozenset({"quiet"})
    assert recorder.invocations[0].values == {}


def test_arguments_after_the_command_are_unparsed(recorder: _Recorder) -> None:
    """Everything after the command name reaches it verbatim."""
    assert main(["check", "--json", "steps", "--other"]) == 0
    assert recorder.invocations[0].args == ("--json", "steps", "--other")
    assert recorder.invocations[0].flags == frozenset()
    assert recorder.invocations[0].values == {}


def test_packages_command_args_forward_through_dispatch(recorder: _Recorder) -> None:
    """The ``packages`` command reaches its module with the verb arguments intact."""
    assert main(["packages", "init-rustup", "/nix/rustup"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="packages",
            args=("init-rustup", "/nix/rustup"),
            flags=frozenset(),
            values={},
        )
    ]


def test_command_exit_code_passes_through(recorder: _Recorder) -> None:
    """The command's own failure code is ``main``'s return value."""
    recorder.exit_code = 7
    assert main(["gc"]) == 7


def test_undeclared_flag_exits_two(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flag the command does not declare is a usage error and nothing dispatches."""
    assert main(["--force", "ai"]) == 2
    assert recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("nucleus: error: ")
    assert "--force" in captured.err
    assert "unknown option" in captured.err


def test_top_level_usage_errors_keep_the_nucleus_owner_token(
    recorder: _Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Top-level usage errors keep nucleus: as the owner-token rule exception.

    The integration owner-token rule governs lines emitted outside a nucleus
    command context; top-level dispatcher output is inside a nucleus invocation.
    """
    assert main(["--force", "ai"]) == 2
    assert capsys.readouterr().err.startswith("nucleus: error: ")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert main(["--force", "ai"]) == 2
    assert capsys.readouterr().err.startswith("\x1b[1mnucleus\x1b[0m: ")


def test_unknown_flag_exits_two(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A flag no command declares is rejected before the command is resolved."""
    assert main(["--nope", "ai"]) == 2
    assert "unknown option '--nope'" in capsys.readouterr().err


def test_unknown_short_flag_exits_two(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A single-letter name no flag carries is rejected like a long one."""
    assert main(["-z", "ai"]) == 2
    assert "unknown option '-z'" in capsys.readouterr().err


def test_unknown_command_exits_two(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first token that is no command name exits 2."""
    assert main(["nope"]) == 2
    assert recorder.invocations == []
    assert "unknown command 'nope'" in capsys.readouterr().err


def test_missing_flag_value_exits_two(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """A value-taking flag at the end of the line exits 2."""
    assert main(["--scope"]) == 2
    assert "--scope needs a value" in capsys.readouterr().err


def test_no_command_prints_help_and_exits_zero(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bare ``nucleus`` prints its help and exits 0."""
    assert main([]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("usage: nucleus [options] <command>\n")
    assert "Declarative cross-host provisioning." in captured.out
    assert recorder.invocations == []


@pytest.mark.parametrize("argv", (["--json"], ["--scope", "user"]))
def test_option_without_command_exits_two(
    argv: Sequence[str],
    recorder: _Recorder,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An option without a command is a usage error, not silent help."""
    assert main(argv) == 2
    assert recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no command given" in captured.err
    assert "usage: nucleus [options] <command>" in captured.err


def test_top_level_choice_flags_accept_declared_values(
    recorder: _Recorder,
) -> None:
    """Top-level parsing accepts every declared enum choice and passes it on."""
    assert main(["--accelerator", "whpx", "vm"]) == 0
    assert main(["--log-compress", "false", "gc"]) == 0
    assert main(["--windows-iso-source", "mido", "vm"]) == 0
    assert main(["--scope", "system", "logs"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="vm",
            args=(),
            flags=frozenset(),
            values={"accelerator": "whpx"},
            prefix=(("accelerator", "whpx"),),
        ),
        Invocation(
            command="gc",
            args=(),
            flags=frozenset(),
            values={"log-compress": "false"},
            prefix=(("log-compress", "false"),),
        ),
        Invocation(
            command="vm",
            args=(),
            flags=frozenset(),
            values={"windows-iso-source": "mido"},
            prefix=(("windows-iso-source", "mido"),),
        ),
        Invocation(
            command="logs",
            args=(),
            flags=frozenset(),
            values={"scope": "system"},
            prefix=(("scope", "system"),),
        ),
    ]


@pytest.mark.parametrize(
    ("argv", "expected"),
    (
        (
            ["--accelerator", "nope", "vm"],
            "--accelerator must be one of: hvf, kvm, tcg, whpx",
        ),
        (
            ["--log-compress", "maybe", "gc"],
            "--log-compress must be one of: true, false",
        ),
        (
            ["--windows-iso-source", "floppy", "vm"],
            "--windows-iso-source must be one of: auto, url, mido",
        ),
        (
            ["--scope", "nope", "logs"],
            "--scope must be one of: user, system",
        ),
    ),
)
def test_top_level_choice_flags_reject_undeclared_values(
    argv: Sequence[str],
    expected: str,
    recorder: _Recorder,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A value outside a top-level flag's declared choices exits 2."""
    assert main(argv) == 2
    assert recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert expected in captured.err


def test_root_merges_pre_command_value_and_boolean_forms(
    live_recorder: _Recorder,
) -> None:
    """Pre-command flags resolve against the selected command's declared arity."""
    assert main(["--user", "alice", "apply"]) == 0
    assert main(["--user=alice", "apply"]) == 0
    assert main(["--user", "svc", "list"]) == 0
    assert main(["--verbose", "apply"]) == 0
    assert [invocation.command for invocation in live_recorder.invocations] == [
        "apply",
        "apply",
        "svc",
        "apply",
    ]
    assert live_recorder.invocations[0].prefix == (("user", "alice"),)
    assert live_recorder.invocations[1].prefix == (("user", "alice"),)
    assert live_recorder.invocations[2].prefix == (("user", True),)
    assert live_recorder.invocations[3].prefix == (("verbose", True),)


def test_root_preserves_repeated_pre_command_optional_values(
    live_recorder: _Recorder,
) -> None:
    """Repeated optional pre-command values keep their order without a traceback."""
    assert main(["--verbose=preflight", "--verbose=rebuild", "apply"]) == 0
    assert main(["--verbose", "--verbose", "apply"]) == 0
    assert live_recorder.invocations[0].prefix == (
        ("verbose", "preflight"),
        ("verbose", "rebuild"),
    )
    assert live_recorder.invocations[1].prefix == (
        ("verbose", True),
        ("verbose", True),
    )


def test_root_help_labels_command_specific_flag_arities(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Conflicting long names render both arities with their command labels."""
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    user_lines = [line for line in out.splitlines() if "--user" in line]
    assert any("<NAME>" in line and "(commands: apply)" in line for line in user_lines)
    assert any(
        "<NAME>" not in line and "(commands: svc)" in line for line in user_lines
    )
    assert "(commands: apply)" in out
    assert "(commands: svc)" in out
    assert "[<STAGE[,STAGE...]>]..." in out


@pytest.mark.parametrize(
    "argv",
    (
        ["--user"],
        ["--user", "alice"],
        ["--user=alice", "nope"],
        ["--user=alice", "svc", "list"],
    ),
)
def test_root_pre_command_failures_exit_two_without_traceback(
    argv: Sequence[str],
    live_recorder: _Recorder,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An ambiguous or invalid pre-command form is a usage error with no traceback."""
    assert main(argv) == 2
    assert live_recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "nucleus: error: " in captured.err
    assert "Traceback" not in captured.err
    assert "usage: nucleus" in captured.err


def test_argv_defaults_to_the_process_arguments(
    recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an argument ``main`` reads ``sys.argv[1:]``."""
    monkeypatch.setattr(sys, "argv", ["nucleus", "--json", "ai"])
    assert main() == 0
    assert recorder.invocations[0].command == "ai"


def test_help_lists_the_public_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` lists every installed command with its summary and exits 0."""
    specs = _live_specs()
    assert main(["--help"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    lines = _block(captured.out, _COMMAND_HEADING)
    assert len(lines) == len(specs)
    expected = sorted((name, spec.summary) for name, spec in specs.items())
    assert tuple(tuple(line.split(None, 1)) for line in lines) == tuple(expected)


def test_help_never_lists_a_hidden_namespace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The activation and supervisor namespaces stay out of the command list."""
    assert main(["--help"]) == 0
    names = {
        line.split()[0] for line in _block(capsys.readouterr().out, _COMMAND_HEADING)
    }
    assert names == set(_live_specs())
    assert "internal" not in names
    assert "run" not in names


def test_help_lists_every_flag_a_command_honours(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The flag block spells every declared option."""
    declared = {
        option.long for spec in _live_specs().values() for option in spec.options
    }
    assert main(["--help"]) == 0
    flags = _block(capsys.readouterr().out, _FLAG_HEADING)
    text = "\n".join(flags)
    for option in declared:
        assert option in text
    assert "-h" in text


def test_root_help_before_a_command_renders_that_command_help(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``nucleus --help apply`` shows apply help, not the root command list."""
    specs = _live_specs()
    assert main(["--help", "apply"]) == 0
    assert capsys.readouterr().out == core_cli.render_help(specs["apply"])
    assert main(["--help", "apply", "status"]) == 0
    assert capsys.readouterr().out == core_cli.render_help(
        specs["apply"], command=("status",)
    )


def test_root_help_rejects_hidden_apply_subcommand(
    live_recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """``nucleus --help apply internal`` is a usage error, not internal help."""
    assert main(["--help", "apply", "internal"]) == 2
    assert live_recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown command 'internal'" in captured.err
    assert "Traceback" not in captured.err
    assert "usage: nucleus" in captured.err


def test_help_after_a_command_passes_through(recorder: _Recorder) -> None:
    """``--help`` after a command is that command's argument, not a usage request."""
    assert main(["gc", "--help"]) == 0
    assert recorder.invocations == [
        Invocation(command="gc", args=("--help",), flags=frozenset(), values={})
    ]


def test_command_spec_help_renders_nested_help_before_dispatch(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A module exposing ``COMMAND_SPEC`` gets shared help rendering for its tree."""
    record = _Recorder()
    spec = CommandSpec(
        name="demo",
        summary="Demo command.",
        description="Demo command.",
        subcommands=(
            Subcommand(
                name="status",
                summary="Show status.",
                handler="demo:status",
                options=(
                    Option(
                        long="--json",
                        short=None,
                        dest="json",
                        takes_value=False,
                        help="Emit JSON",
                    ),
                ),
            ),
        ),
    )
    module = _module(record.handle)
    vars(module)["COMMAND_SPEC"] = spec
    _install(monkeypatch, (_EntryPoint(name="ai", target=module),))
    assert main(["ai", "status", "--help"]) == 0
    assert capsys.readouterr().err == ""
    assert record.invocations == [
        Invocation(
            command="ai",
            args=("status", "--help"),
            flags=frozenset(),
            values={},
        )
    ]
    assert main(["ai"]) == 0
    assert record.invocations[-1] == Invocation(
        command="ai", args=(), flags=frozenset(), values={}
    )


def test_hidden_namespaces_dispatch_to_their_command(recorder: _Recorder) -> None:
    """The activation and supervisor entries reach their owning command."""
    assert main(["apply", "internal", "pre"]) == 0
    assert main(["apply", "internal", "post"]) == 0
    assert main(["svc", "run", "local.example"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="apply", args=("internal", "pre"), flags=frozenset(), values={}
        ),
        Invocation(
            command="apply", args=("internal", "post"), flags=frozenset(), values={}
        ),
        Invocation(
            command="svc", args=("run", "local.example"), flags=frozenset(), values={}
        ),
    ]


def test_missing_entry_point_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command with no entry point exits 1 and names both it and the group."""
    _install(monkeypatch, ())
    assert main(["ai"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert "unexpected argument 'ai'" in err
    assert "usage: nucleus" in err


def test_module_without_main_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A module that exposes no ``main`` callable exits 1 instead of raising."""
    module = ModuleType("nucleus_fake")
    vars(module)["COMMAND_SPEC"] = _fake_spec()
    _install(monkeypatch, (_EntryPoint(name="ai", target=module),))
    assert main(["ai"]) == 1
    err = capsys.readouterr().err
    assert "'ai'" in err
    assert "'main'" in err


def test_entry_point_value_must_be_a_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An entry point that loads something other than a module exits 1."""
    _install(monkeypatch, (_EntryPoint(name="ai", target=0),))
    assert main(["ai"]) == 1
    assert "registers int, not a module" in capsys.readouterr().err


def test_import_failure_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command package that fails to import reports one line, not a traceback."""
    _install(
        monkeypatch,
        (_EntryPoint(name="ai", failure=SyntaxError("invalid syntax")),),
    )
    assert main(["ai"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert "'ai'" in err
    assert "invalid syntax" in err
    assert "Traceback" not in err


def test_unreadable_entry_point_group_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failure reading the entry-point group reports one line, not a traceback."""

    def entry_points(*, group: str) -> tuple[_EntryPoint, ...]:
        """Fail the way a corrupted distribution metadata directory does."""
        raise ValueError("broken metadata")

    monkeypatch.setattr(metadata, "entry_points", entry_points)
    assert main(["ai"]) == 1
    err = capsys.readouterr().err
    assert "broken metadata" in err
    assert "Traceback" not in err


def test_target_lookup_failure_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A module whose lookup raises exits 1 with one line, not a traceback."""
    module = ModuleType("nucleus_fake")
    vars(module)["COMMAND_SPEC"] = _fake_spec()

    def explode(name: str) -> object:
        """Fail every attribute lookup after the module's own names."""
        raise RuntimeError(f"cannot resolve {name}")

    vars(module)["__getattr__"] = explode
    _install(monkeypatch, (_EntryPoint(name="ai", target=module),))
    assert main(["ai"]) == 1
    err = capsys.readouterr().err
    assert "'ai'" in err
    assert "cannot resolve main" in err
    assert "Traceback" not in err


def test_utils_cli_import_failure_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A broken ``nucleus_utils.cli`` import reports one line, not a traceback."""
    monkeypatch.setitem(sys.modules, "nucleus_utils.cli", None)
    assert main(["utils", "--help"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert captured.err.startswith(
        "nucleus: error: command 'utils' failed to provide 'COMMAND_SPEC': "
    )
    assert "Traceback" not in captured.err


def test_svc_cli_import_failure_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A broken ``nucleus_svc.cli`` import reports one line, not a traceback."""
    monkeypatch.setitem(sys.modules, "nucleus_svc.cli", None)
    assert main(["svc", "--help"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert captured.err.startswith(
        "nucleus: error: command 'svc' failed to provide 'COMMAND_SPEC': "
    )
    assert "Traceback" not in captured.err


def test_command_modules_dispatch_to_the_mapped_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A static map resolves the command and parses its flags as usual."""
    record = _Recorder()
    _install_modules(monkeypatch, {"nucleus_fake": _module(record.handle)})
    assert main(["--json", "ai", "--arg"], command_modules={"ai": "nucleus_fake"}) == 0
    assert record.invocations == [
        Invocation(
            command="ai",
            args=("--arg",),
            flags=frozenset({"json"}),
            values={},
            prefix=(("json", True),),
        )
    ]
    assert capsys.readouterr().err == ""


def test_command_modules_import_failure_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A mapped module that cannot import reports one line, not a traceback."""
    _install_modules(monkeypatch, {"nucleus_broken": SyntaxError("invalid syntax")})
    assert main(["ai"], command_modules={"ai": "nucleus_broken"}) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert len(err.splitlines()) == 1
    assert "'ai'" in err
    assert "invalid syntax" in err
    assert "Traceback" not in err


def test_command_modules_module_without_main_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A mapped module that exposes no ``main`` callable exits 1."""
    module = ModuleType("nucleus_fake")
    vars(module)["COMMAND_SPEC"] = _fake_spec()
    _install_modules(monkeypatch, {"nucleus_fake": module})
    assert main(["ai"], command_modules={"ai": "nucleus_fake"}) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert len(err.splitlines()) == 1
    assert "'ai'" in err
    assert "'main'" in err


def test_command_modules_missing_command_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command absent from the static map is rejected as unknown usage."""
    _install_modules(monkeypatch, {})
    assert main(["ai"], command_modules={"gc": "nucleus_gc"}) == 2
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: unknown command 'ai'")
    assert "usage: nucleus" in err


def test_global_noninteractive_flag_is_stripped_and_published(
    recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The root flag is removed from the prefix and sets the strict marker."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "ai"]) == 0
    assert recorder.invocations == [
        Invocation(command="ai", args=(), flags=frozenset(), values={})
    ]
    assert recorder.noninteractive == ["1"]
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_flag_restores_the_prior_environment(
    recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marker restores the value the process had before dispatch."""
    for prior in ("0", "1"):
        monkeypatch.setenv(sudo.NONINTERACTIVE_ENV, prior)
        assert main(["--non-interactive", "ai"]) == 0
        assert recorder.noninteractive[-1] == "1"
        assert os.environ[sudo.NONINTERACTIVE_ENV] == prior


def test_global_noninteractive_flag_rejects_a_duplicate(
    recorder: _Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A second occurrence before the command is a usage error."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "--non-interactive", "ai"]) == 2
    assert recorder.invocations == []
    err = capsys.readouterr().err
    assert "--non-interactive" in err
    assert "only once" in err
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_flag_after_command_reaches_command_parser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The flag after the command is unknown to that command's strict parser."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["logs", "--non-interactive"]) == 2
    assert "unknown option '--non-interactive'" in capsys.readouterr().err
    assert main(["--non-interactive", "logs", "--non-interactive"]) == 2
    assert "unknown option '--non-interactive'" in capsys.readouterr().err
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_flag_preserves_command_options(
    live_recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The global flag leaves ``--verbose`` and ``--min-free-bytes`` intact."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "--verbose=preflight", "apply"]) == 0
    assert main(["--non-interactive", "--min-free-bytes", "0", "apply"]) == 0
    assert [invocation.prefix for invocation in live_recorder.invocations] == [
        (("verbose", "preflight"),),
        (("min-free-bytes", "0"),),
    ]
    assert live_recorder.noninteractive == ["1", "1"]
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_help_renders_root_help_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--help`` with the global flag renders root help listing the flag once."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "--help"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("usage: nucleus [options] <command>\n")
    assert captured.out.count("--non-interactive") == 1
    assert main(["--help", "--non-interactive"]) == 0
    assert capsys.readouterr().out.count("--non-interactive") == 1


def test_global_noninteractive_command_help_does_not_advertise_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command's help omits the root-only flag."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "logs", "--help"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == core_cli.render_help(_live_specs()["logs"])
    assert "--non-interactive" not in captured.out
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_without_command_exits_two(
    recorder: _Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare global flag names the missing command and exits 2."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive"]) == 2
    assert recorder.invocations == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no command given" in captured.err
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_with_unknown_global_flag_exits_two(
    recorder: _Recorder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unknown flag beside the global flag stays a strict usage error."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    assert main(["--non-interactive", "--nope", "ai"]) == 2
    assert recorder.invocations == []
    assert "unknown option '--nope'" in capsys.readouterr().err
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_global_noninteractive_reaches_update_with_the_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The root flag reaches update with the strict marker in its environment."""
    monkeypatch.delenv(sudo.NONINTERACTIVE_ENV, raising=False)
    record = _Recorder()
    specs = _live_specs()
    module = ModuleType("nucleus_update")
    vars(module)["main"] = record.handle
    vars(module)["COMMAND_SPEC"] = specs["update"]
    _install(monkeypatch, (_EntryPoint(name="update", target=module),))
    assert main(["--non-interactive", "update"]) == 0
    assert record.invocations == [
        Invocation(command="update", args=(), flags=frozenset(), values={})
    ]
    assert record.noninteractive == ["1"]
    assert sudo.NONINTERACTIVE_ENV not in os.environ


def test_update_rejects_noninteractive_after_the_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The update command has no local flag and rejects one after its name."""
    invocation = Invocation("update", ("--non-interactive",), frozenset(), {})
    assert update_cli.main(invocation) == 2
    err = capsys.readouterr().err
    assert "unknown option '--non-interactive'" in err
    assert all(
        option.long != "--non-interactive" for option in update_cli.COMMAND_SPEC.options
    )

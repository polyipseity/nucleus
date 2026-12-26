"""Behavioural tests for the ``nucleus`` entry point and its dispatch."""

import importlib
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from types import ModuleType
from typing import cast

import pytest

from nucleus import Invocation, main
from nucleus.core.cli import CommandSpec, Option, Subcommand
from nucleus.core.flags import COMMAND_FLAGS, COMMAND_SUMMARIES, FLAGS

"""Public API of this test module (empty)."""
__all__ = ()

"""The heading that opens the command list in ``--help``."""
_COMMAND_HEADING = "commands:"

"""The heading that opens the flag list in ``--help``."""
_FLAG_HEADING = "options:"


@pytest.fixture(autouse=True)
def plain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable colour so the F1 assertions read the plain line."""
    monkeypatch.setenv("NO_COLOR", "1")


@dataclass(slots=True)
class _Recorder:
    """The fake command every entry point in these tests points at."""

    invocations: list[Invocation] = field(default_factory=list)
    exit_code: int = 0

    def handle(self, invocation: Invocation) -> int:
        """Record ``invocation`` and return the configured exit code."""
        self.invocations.append(invocation)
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
    _install(
        monkeypatch,
        tuple(_EntryPoint(name=name, target=module) for name in sorted(COMMAND_FLAGS)),
    )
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


def _honoured() -> frozenset[str]:
    """Return every flag key at least one command honours."""
    return frozenset(key for keys in COMMAND_FLAGS.values() for key in keys)


def test_declared_flag_parses(recorder: _Recorder) -> None:
    """A flag the command declares reaches it, and dispatch returns 0."""
    assert main(["--json", "ai"]) == 0
    assert recorder.invocations == [
        Invocation(command="ai", args=(), flags=frozenset({"json"}), values={})
    ]


def test_flag_value_is_consumed(recorder: _Recorder) -> None:
    """A value-taking flag swallows its value and carries it on the invocation."""
    assert main(["--scope", "user", "logs"]) == 0
    assert recorder.invocations == [
        Invocation(
            command="logs",
            args=(),
            flags=frozenset({"scope"}),
            values={"scope": "user"},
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
    assert "'ai'" in captured.err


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
            flags=frozenset({"accelerator"}),
            values={"accelerator": "whpx"},
        ),
        Invocation(
            command="gc",
            args=(),
            flags=frozenset({"log-compress"}),
            values={"log-compress": "false"},
        ),
        Invocation(
            command="vm",
            args=(),
            flags=frozenset({"windows-iso-source"}),
            values={"windows-iso-source": "mido"},
        ),
        Invocation(
            command="logs",
            args=(),
            flags=frozenset({"scope"}),
            values={"scope": "system"},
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


def test_argv_defaults_to_the_process_arguments(
    recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an argument ``main`` reads ``sys.argv[1:]``."""
    monkeypatch.setattr(sys, "argv", ["nucleus", "--json", "ai"])
    assert main() == 0
    assert recorder.invocations[0].command == "ai"


def test_help_lists_the_public_commands(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--help`` lists all 14 commands with their summaries and exits 0."""
    assert main(["--help"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    lines = _block(captured.out, _COMMAND_HEADING)
    assert len(lines) == 14
    expected = sorted(COMMAND_SUMMARIES.items())
    assert tuple(tuple(line.split(None, 1)) for line in lines) == tuple(expected)
    assert recorder.invocations == []


def test_help_never_lists_a_hidden_namespace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The activation and supervisor namespaces stay out of the command list."""
    assert main(["--help"]) == 0
    names = {
        line.split()[0] for line in _block(capsys.readouterr().out, _COMMAND_HEADING)
    }
    assert names == set(COMMAND_FLAGS)
    assert "internal" not in names
    assert "run" not in names


def test_help_lists_every_flag_a_command_honours(
    recorder: _Recorder, capsys: pytest.CaptureFixture[str]
) -> None:
    """The flag block spells every honoured table entry exactly once."""
    assert main(["--help"]) == 0
    output = capsys.readouterr().out
    flags = _block(output, _FLAG_HEADING)
    assert len(flags) == len(_honoured())
    for key in sorted(_honoured()):
        flag = FLAGS[key]
        spelled = [line for line in flags if flag.long in line.split()]
        assert len(spelled) == 1, flag.long
        assert flag.description in spelled[0], flag.long
        assert "(command: " in spelled[0], flag.long
    assert recorder.invocations == []


def test_help_excludes_flags_no_command_honours(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No flag survives in the table or the help block once its command retires."""
    assert main(["--help"]) == 0
    flags = _block(capsys.readouterr().out, _FLAG_HEADING)
    assert set(FLAGS) == _honoured()
    assert len(flags) == len(FLAGS)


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
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("usage: nucleus demo status [options]\n")
    assert "--json" in captured.out
    assert record.invocations == []
    assert main(["ai"]) == 0
    assert capsys.readouterr().out.startswith(
        "usage: nucleus demo [options] <command>\n"
    )
    assert record.invocations == []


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
    assert main(["ai"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert "'ai'" in err
    assert "nucleus.commands" in err


def test_module_without_main_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A module that exposes no ``main`` callable exits 1 instead of raising."""
    module = ModuleType("nucleus_fake")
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
        "nucleus: error: command 'utils' failed to provide 'main': "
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
        "nucleus: error: command 'svc' failed to provide 'main': "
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
        Invocation(command="ai", args=("--arg",), flags=frozenset({"json"}), values={})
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
    """A command absent from the static map is a broken installation, not usage."""
    _install_modules(monkeypatch, {})
    assert main(["ai"], command_modules={"gc": "nucleus_gc"}) == 1
    err = capsys.readouterr().err
    assert err.startswith("nucleus: error: ")
    assert len(err.splitlines()) == 1
    assert "'ai'" in err
    assert "static command map" in err

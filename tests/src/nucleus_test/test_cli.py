"""Tests for the ``nucleus test`` entry point's arguments, help text, and exit codes."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import output
from nucleus.core.cli import parse, render_help
from nucleus.core.platform_ import Host
from nucleus.core.steps import Step
from nucleus_test import cli, registration, runner
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()

"""The usage text the command prints, which callers script against."""
_USAGE = render_help(cli.COMMAND_SPEC)


def _options(*args: str) -> cli._Options:
    """Return the options the command parsers resolves for ``args``."""
    return cli._options_from_parsed(parse(cli.COMMAND_SPEC, args))


def _invocation(
    *args: str,
    flags: frozenset[str] = frozenset(),
    values: dict[str, str] | None = None,
) -> Invocation:
    """Return the invocation ``args`` after the ``test`` command name."""
    return Invocation("test", args, flags, {} if values is None else values)


def test_help_prints_the_caller_facing_text(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` prints the documented usage byte for byte and exits 0."""
    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == _USAGE


def test_short_help_matches_the_long_form(capsys: pytest.CaptureFixture[str]) -> None:
    """``-h`` is the same request as ``--help``."""
    assert cli.main(_invocation("-h")) == 0
    assert capsys.readouterr().out == _USAGE


def test_list_steps_prints_every_id_in_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--list-steps`` prints one id per line, in registration order."""
    assert cli.main(_invocation("--list-steps")) == 0
    assert capsys.readouterr().out == (
        "nix-tests\npowershell-lint-test\npytest\nsystem-config-eval\n"
    )


def test_unknown_argument_exits_one_with_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported token is an F1 error followed by the usage, and exits 2."""
    assert cli.main(_invocation("--bogus")) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("test: error: unknown option '--bogus'\n")
    assert "usage: nucleus test [options]" in captured.err


def test_positional_argument_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    """The command runs the whole suite, so a path is a caller mistake."""
    assert cli.main(_invocation("tests/src/nucleus_test")) == 2
    assert "unexpected argument 'tests/src/nucleus_test'" in capsys.readouterr().err


def test_unknown_step_id_names_the_known_ones(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An id that names no step lists the ids that exist."""
    assert cli.main(_invocation("--only-steps=nope")) == 2
    error = capsys.readouterr().err.splitlines()[0]
    assert error.startswith("test: error: unknown step id 'nope' in --only-steps")
    assert error.endswith(
        ", known: nix-tests, powershell-lint-test, pytest, system-config-eval"
    )


def test_malformed_timeout_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-numeric ``NUCLEUS_STEP_TIMEOUT`` exits 2."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")
    assert cli.main(_invocation()) == 2
    assert capsys.readouterr().err == (
        "test: error: NUCLEUS_STEP_TIMEOUT must be whole seconds (got 'soon')\n"
    )


@pytest.mark.parametrize(("raw", "expected"), [("0", None), ("60", 60)])
def test_timeout_reads_whole_seconds(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: int | None
) -> None:
    """A positive value bounds each step; zero asks for no bound at all."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", raw)
    assert cli._timeout() == expected


def test_timeout_defaults_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset variable defaults to the 600-second base."""
    monkeypatch.delenv("NUCLEUS_STEP_TIMEOUT", raising=False)
    assert cli._timeout() == cli._DEFAULT_TIMEOUT


def test_every_variable_is_rejected() -> None:
    """The removed verbose spellings fail as unknown test arguments."""
    for token in ("--verbose", "--verbose=nix-tests", "--no-verbose"):
        with pytest.raises(Exception, match=r"unknown option"):
            parse(cli.COMMAND_SPEC, (token,))


def test_fail_fast_is_the_default_and_the_flag_overrides_it() -> None:
    """``--fail-fast`` is the default; ``--no-fail-fast`` accumulates failures."""
    assert _options().fail_fast is True
    assert _options("--no-fail-fast").fail_fast is False
    assert _options("--no-fail-fast", "--fail-fast").fail_fast is True


def test_quiet_comes_from_either_spelling() -> None:
    """``-q`` and ``--quiet`` both ask for quiet."""
    assert _options("-q").quiet is True
    assert _options("--quiet").quiet is True


def test_only_steps_is_split_on_commas() -> None:
    """The id list arrives comma-separated."""
    assert _options("--only-steps=nix-tests, denied").only == (
        "nix-tests",
        "denied",
    )
    assert _options().only is None


def test_help_wins_over_a_malformed_timeout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Usage must answer without reading a deadline the run would have refused."""
    monkeypatch.setenv("NUCLEUS_STEP_TIMEOUT", "soon")

    assert cli.main(_invocation("--help")) == 0
    assert capsys.readouterr().out == _USAGE


def _bare_options() -> cli._Options:
    """Return the options a bare ``nucleus test`` invocation resolves to."""
    return cli._Options(
        list_steps=False,
        only=None,
        quiet=False,
        fail_fast=True,
    )


def _stub_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Answer the run's probes, checkout lookup, and prepared file list."""
    monkeypatch.setattr(cli.runner, "preflight", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.repo, "repository_root", lambda: tmp_path)
    monkeypatch.setattr(
        cli.runner,
        "prepare",
        lambda _root, run_dir: runner.Files(wave=run_dir, nix_config="", nix_files=()),
    )


def test_a_step_the_host_cannot_run_never_runs_its_prepare(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host capability skips the step before its prepare, and names the token.

    Windows has no Nix and no prepare hook can install it, so starting that
    hook first only replaced the skip with a crash inside the hook.
    """
    prepared: list[str] = []
    monkeypatch.setattr(registration, "current_host", lambda: Host.WINDOWS)
    _stub_runner(monkeypatch, tmp_path)

    def prepare(_root: Path) -> int:
        """Record the call a step this host cannot run must not make."""
        prepared.append("called")
        return 0

    steps = (
        Step(
            number=1,
            name="Nix suite",
            run=lambda _context, _paths: 0,
            id="nix-suite",
            requires=("nix",),
            prepare=prepare,
        ),
    )

    assert cli._run(steps, steps, _bare_options(), output.palette()) == 0
    assert prepared == []
    assert "not applicable (requires: nix)" in capsys.readouterr().out


def test_a_preparable_input_still_runs_its_prepare_and_then_the_step(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CI provisioning path keeps its hook, which is what makes the token met.

    The machine key is a file, so the hook runs before the prerequisite is
    asked; filtering by the whole unmet set would skip that hook and leave the
    step skipped on every CI runner.
    """
    prepared: list[str] = []
    ran: list[int] = []
    monkeypatch.setattr(registration, "current_host", lambda: Host.MACOS)
    monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(tmp_path / "absent.txt"))
    _stub_runner(monkeypatch, tmp_path)

    def prepare(_root: Path) -> int:
        """Provision the key this step's own prerequisite asks about."""
        key = tmp_path / "machine.txt"
        key.write_text("AGE-SECRET-KEY-1\n", encoding="utf-8")
        monkeypatch.setenv("NUCLEUS_MACHINE_AGE_KEY_FILE", str(key))
        prepared.append("called")
        return 0

    def body(_context: RunContext, _paths: tuple[str, ...]) -> int:
        """Record that the step ran."""
        ran.append(1)
        return 0

    steps = (
        Step(
            number=1,
            name="System config eval",
            run=body,
            id="system-config-eval",
            requires=("sops-machine-key",),
            prepare=prepare,
        ),
    )

    assert cli._run(steps, steps, _bare_options(), output.palette()) == 0
    assert prepared == ["called"]
    assert ran == [1]
    assert "not applicable" not in capsys.readouterr().out

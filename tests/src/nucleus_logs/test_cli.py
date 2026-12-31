"""Tests for the logs dispatcher: subcommands, usage, and exit codes."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import render_help
from nucleus_logs import cli

"""Rendered usage text for the command specification."""
_USAGE = render_help(cli.COMMAND_SPEC)

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(
    args: list[str],
    *,
    flags: frozenset[str] = frozenset(),
    values: Mapping[str, str] | None = None,
) -> int:
    """Run ``nucleus logs`` with ``args`` after the command name."""
    return cli.main(Invocation("logs", tuple(args), flags, values or {}))


@pytest.mark.parametrize("token", ("-h", "--help"))
def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str], token: str) -> None:
    """Every help spelling prints the full usage block to stdout and exits 0."""
    assert _invoke([token]) == 0
    out = capsys.readouterr().out
    assert out == _USAGE
    assert "--list-logs" in out
    assert "-h, --help" in out


def test_list_logs_prints_each_name_once(
    capsys: pytest.CaptureFixture[str], logs_dir: Path, system_logs: Path
) -> None:
    """The name list carries live logs only, sorted, from the selected root."""
    (logs_dir / "app.log").write_text("")
    (logs_dir / "app.1.log").write_text("")
    (logs_dir / "zeta.log").write_text("")
    (logs_dir / "notes.txt").write_text("")
    (system_logs / "svc.log").write_text("")
    assert _invoke(["--list-logs"]) == 0
    assert capsys.readouterr().out == "app\nzeta\n"


def test_list_logs_skips_archives_and_directories_named_like_a_log(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """Rotated history and a directory are not log identities, whatever their name."""
    (logs_dir / "alpha.log").write_text("")
    (logs_dir / "alpha.log.1").write_text("")
    (logs_dir / "alpha.log.1.gz").write_text("")
    (logs_dir / "subdir.log").mkdir()
    assert _invoke(["--list-logs"]) == 0
    assert capsys.readouterr().out == "alpha\n"


def test_list_logs_honours_the_scope_flag(
    capsys: pytest.CaptureFixture[str], system_logs: Path
) -> None:
    """``--scope system`` reads the SYSTEM root, and the global form does too."""
    (system_logs / "svc.log").write_text("")
    assert _invoke(["--list-logs", "--scope", "system"]) == 0
    assert capsys.readouterr().out == "svc\n"
    assert _invoke([], flags=frozenset({"list-logs"}), values={"scope": "system"}) == 0
    assert capsys.readouterr().out == "svc\n"


def test_list_logs_rejects_an_unknown_option(
    capsys: pytest.CaptureFixture[str], logs_dir: Path
) -> None:
    """A token the name list does not act on is refused, not ignored."""
    assert _invoke(["--list-logs", "stray"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "logs: error: unknown command 'stray'" in captured.err


def test_missing_subcommand_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation prints the shared help and exits zero."""
    assert _invoke([]) == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert captured.err == ""


def test_unknown_subcommand_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A word outside the subcommand set is refused the shared way."""
    assert _invoke(["frobnicate"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("logs: error: unknown command 'frobnicate'\n")
    assert "usage: nucleus logs [options] <command>" in captured.err


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (["append", "app", "--compress", "true"], "unknown option '--compress'"),
        (["label", "id", "correct", "--scope", "user"], "unknown option '--scope'"),
        (["rotate", "stray"], "unexpected argument 'stray'"),
        (["show", "one", "two"], "unexpected argument 'two'"),
        (["stats", "--scope"], "--scope needs a value"),
        (["append"], "missing required argument 'log-name'"),
        (["label", "id"], "missing required argument 'verdict'"),
        (["label", "id", "correct", "extra"], "unexpected argument 'extra'"),
    ),
)
def test_argument_errors_exit_two(
    capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    """Each refusal prints its message and exits 2."""
    assert _invoke(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("logs: error: ")
    assert message in captured.err


@pytest.mark.parametrize(
    "args",
    (
        ["stats", "--scope", "bogus"],
        ["show", "app", "--scope", "bogus"],
    ),
)
def test_unknown_scope_is_refused(
    capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    """A typo in ``--scope`` fails instead of reading the USER tree."""
    assert _invoke(args) == 2
    assert "--scope must be one of: user, system" in capsys.readouterr().err


def test_a_scope_before_the_subcommand_is_validated(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The global spelling of ``--scope`` is validated before dispatch."""
    assert _invoke(["label", "id", "correct"], values={"scope": "bogus"}) == 2
    assert "--scope must be one of: user, system" in capsys.readouterr().err


def test_an_interrupt_exits_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An interrupted read ends the command with the conventional status."""

    def interrupt(_invocation: Invocation) -> int:
        """Stand in for a dispatch the operator interrupted."""
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", interrupt)
    assert _invoke(["tail", "app"]) == 130
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "invocation",
    (
        Invocation("logs", ("--scope", "user"), frozenset(), {}),
        Invocation(
            "logs",
            (),
            frozenset({"scope"}),
            {"scope": "user"},
            prefix=(("scope", "user"),),
        ),
    ),
)
def test_option_only_missing_action_exits_two_with_usage(
    invocation: Invocation, capsys: pytest.CaptureFixture[str]
) -> None:
    """An option-only or pre-command invocation names the missing action."""
    assert cli.main(invocation) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "logs: error: missing action, " in captured.err
    assert "usage: nucleus logs " in captured.err

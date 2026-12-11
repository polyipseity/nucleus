"""Tests for the logs dispatcher: subcommands, usage, and exit codes."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_logs import cli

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


@pytest.mark.parametrize("token", ("-h", "--help", "help"))
def test_help_prints_the_usage(capsys: pytest.CaptureFixture[str], token: str) -> None:
    """Every help spelling prints the full usage block to stdout and exits 0."""
    assert _invoke([token]) == 0
    out = capsys.readouterr().out
    assert out == cli._USAGE
    assert out.startswith(
        "usage: nucleus logs <subcommand> [options] | --list-logs [--scope "
        "<user|system>]\n"
    )
    assert out.endswith("  -h|--help                Show usage.\n")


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
    assert _invoke(["--list-logs", "stray"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "logs: error: unsupported option 'stray' for --list-logs\n"


def test_missing_subcommand_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation writes one error line, then the usage, and exits 1."""
    assert _invoke([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "logs: error: missing subcommand (append, expire, gc, label, "
        "provision-tree, rotate, show, stats, tail)\n" + cli._USAGE
    )


def test_unknown_subcommand_prints_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A word outside the subcommand set is refused the same way."""
    assert _invoke(["frobnicate"]) == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "logs: error: unknown subcommand 'frobnicate' (append, expire, gc, label, "
        "provision-tree, rotate, show, stats, tail)\n" + cli._USAGE
    )


@pytest.mark.parametrize(
    ("args", "message"),
    (
        (["append", "app", "--compress", "true"], "unsupported option"),
        (["label", "id", "correct", "--scope", "user"], "unsupported option"),
        (["rotate", "stray"], "takes no positional argument"),
        (["show", "one", "two"], "takes exactly one log name"),
        (["stats", "--scope"], "requires a value"),
        (["append"], "requires a log name"),
        (["label", "id"], "requires an id and a verdict"),
        (["label", "id", "correct", "extra"], "takes an id and a verdict"),
    ),
)
def test_argument_errors_exit_one(
    capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    """Each refusal keeps the shell's wording and exit status."""
    assert _invoke(args) == 1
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
    assert _invoke(args) == 1
    assert capsys.readouterr().err == (
        "logs: error: unknown scope 'bogus' (expected user or system)\n"
    )


def test_a_scope_before_the_subcommand_is_validated(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The global spelling of ``--scope`` is checked even for a group that ignores it."""
    assert _invoke(["label", "id", "correct"], values={"scope": "bogus"}) == 1
    assert capsys.readouterr().err == (
        "logs: error: unknown scope 'bogus' (expected user or system)\n"
    )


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

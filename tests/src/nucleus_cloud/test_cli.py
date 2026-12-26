"""Parse and dispatch tests for the ``nucleus cloud`` entry point."""

from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core.cli import render_help
from nucleus_cloud import cli

"""Rendered usage text for the command specification."""
_USAGE = render_help(cli.COMMAND_SPEC)

from .conftest import Runner, set_registry

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("cloud", arguments, frozenset(), {}))


def test_help_prints_the_usage_text_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` prints the shared contract with no registry read."""
    assert _run("--help") == 0
    captured = capsys.readouterr()
    assert captured.out == _USAGE
    assert "--list-replicas" in captured.out
    assert captured.err == ""
    assert _run("-h") == 0
    assert capsys.readouterr().out == _USAGE


def test_no_arguments_prints_help_and_help_word_is_unknown(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation prints help; the word ``help`` is not special."""
    assert _run() == 0
    assert capsys.readouterr().out == _USAGE
    assert _run("help") == 2
    assert "unknown command 'help'" in capsys.readouterr().err


def test_unsupported_subcommand_reports_it_and_repeats_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported subcommand writes one error line and the usage to stderr."""
    assert _run("nope") == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("cloud: error: unknown command 'nope'\n")
    assert captured.out == ""


def test_list_replicas_prints_the_configured_ids_sorted_and_unique(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """The list surface is what completions read, so duplicates collapse."""
    assert _run("--list-replicas") == 0
    assert capsys.readouterr().out == "GoogleDrive\nPush\niCloud\n"


def test_list_replicas_wins_over_the_action_and_its_arguments(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """The replicas flag wins over the action and its arguments."""
    assert _run("status", "--list-replicas") == 0
    assert capsys.readouterr().out == "GoogleDrive\nPush\niCloud\n"


def test_list_replicas_is_honoured_from_the_global_flag(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None
) -> None:
    """``nucleus --list-replicas cloud`` passes the flag, not the argument."""
    status = cli.main(Invocation("cloud", (), frozenset({"list-replicas"}), {}))
    assert status == 0
    assert capsys.readouterr().out == "GoogleDrive\nPush\niCloud\n"


def test_list_replicas_reads_the_repo_root_flag(
    capsys: pytest.CaptureFixture[str], repo: Path, host: None, runner: Runner
) -> None:
    """``--repo-root`` names the checkout the registry is assembled from."""
    set_registry(repo, {"primaryUser": "tester", "tester": {"cloudDrives": {}}})
    assert _run("--list-replicas", "--repo-root", str(repo)) == 0
    assert capsys.readouterr().out == ""


def test_list_replicas_reads_the_attached_repo_root_flag(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
    tmp_path: Path,
) -> None:
    """The ``--repo-root=PATH`` spelling ``reset`` accepts works here too."""
    other = tmp_path / "other"
    (other / "src" / "users").mkdir(parents=True)
    set_registry(
        other,
        {
            "primaryUser": "tester",
            "tester": {"cloudDrives": {"replicas": [{"id": "Attached"}]}},
        },
    )
    assert _run("--list-replicas", f"--repo-root={other}") == 0
    assert capsys.readouterr().out == "Attached\n"


def test_list_replicas_refuses_a_repo_root_without_a_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A valueless flag is a caller mistake, not a fallback to the recorded checkout."""
    assert _run("--list-replicas", "--repo-root") == 2
    assert "--repo-root needs a value" in capsys.readouterr().err
    assert _run("--list-replicas", "--repo-root=") == 2
    assert "--repo-root requires a non-empty value" in capsys.readouterr().err


def test_list_replicas_prints_nothing_without_a_primary_user(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A registry that names no primary user has no replica ids to print."""
    set_registry(repo, {"tester": {"cloudDrives": {}}})
    assert _run("--list-replicas") == 0
    assert capsys.readouterr().out == ""


def test_list_replicas_skips_an_id_that_is_not_a_string(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A replica id that is null or false is dropped, so only string ids are listed."""
    set_registry(
        repo,
        {
            "primaryUser": "tester",
            "tester": {
                "cloudDrives": {
                    "replicas": [{"id": None}, {"id": False}, {"id": "Kept"}]
                }
            },
        },
    )
    assert _run("--list-replicas") == 0
    assert capsys.readouterr().out == "Kept\n"


@pytest.mark.parametrize(
    "invocation",
    (
        Invocation(
            "cloud",
            (
                "--repo-root",
                ".",
            ),
            frozenset(),
            {},
        ),
        Invocation(
            "cloud",
            (),
            frozenset({"repo-root"}),
            {"repo-root": "."},
            prefix=(("repo-root", "."),),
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
    assert "cloud: error: missing action (" in captured.err
    assert "usage: nucleus cloud " in captured.err

"""Parse and dispatch tests for the ``nucleus cloud`` entry point."""

import json
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus_cloud import cli, usage

from .conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("cloud", arguments, frozenset(), {}))


def _loader(repo: Path) -> tuple[str, ...]:
    """Return the argv prefix of the user-registry loader in ``repo``."""
    return (str(repo / "src" / "scripts" / "lib" / "load-user-registry.sh"),)


def test_help_prints_the_shell_text_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--help`` prints the 30-line contract with no registry read."""
    assert _run("--help") == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("usage: cloud.sh setup|reset|sync|status|restart")
    assert len(captured.out.splitlines()) == 30
    assert captured.err == ""
    assert _run("-h") == 0
    assert capsys.readouterr().out.startswith("usage: cloud.sh ")


def test_no_arguments_and_the_help_word_print_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A bare invocation and ``help`` both print the usage and exit zero."""
    assert _run() == 0
    assert capsys.readouterr().out == usage.TEXT
    assert _run("help") == 0
    assert capsys.readouterr().out.startswith("usage: cloud.sh ")


def test_unsupported_subcommand_reports_it_and_repeats_the_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The shell paired its error line with ``usage >&2``."""
    assert _run("nope") == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "cloud: error: unsupported subcommand 'nope'\n" + usage.TEXT
    )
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
    """The shell scanned every token before it dispatched, so the flag wins."""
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
    """``--repo-root`` names the checkout the loader runs from."""
    assert _run("--list-replicas", "--repo-root", str(repo)) == 0
    capsys.readouterr()
    assert runner.argv(*_loader(repo))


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
    runner.rule(
        _loader(other),
        out=json.dumps(
            {
                "primaryUser": "tester",
                "tester": {"cloudDrives": {"replicas": [{"id": "Attached"}]}},
            }
        ),
    )
    assert _run("--list-replicas", f"--repo-root={other}") == 0
    assert capsys.readouterr().out == "Attached\n"
    assert runner.argv(*_loader(other))
    assert not runner.argv(*_loader(repo))


def test_list_replicas_refuses_a_repo_root_without_a_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A valueless flag is a caller mistake, not a fallback to the recorded checkout."""
    assert _run("--list-replicas", "--repo-root") == 1
    assert capsys.readouterr().err == "cloud: error: --repo-root requires a value\n"
    assert _run("--list-replicas", "--repo-root=") == 1
    assert (
        capsys.readouterr().err
        == "cloud: error: --repo-root requires a non-empty value\n"
    )


def test_list_replicas_prints_nothing_without_a_primary_user(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """A registry that names no primary user has no replica ids to print."""
    runner.rule(_loader(repo), out=json.dumps({"tester": {"cloudDrives": {}}}))
    assert _run("--list-replicas") == 0
    assert capsys.readouterr().out == ""


def test_list_replicas_skips_an_id_that_is_not_a_string(
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    host: None,
    runner: Runner,
) -> None:
    """``jq``'s ``.id // empty`` dropped a null or false id, so the port does too."""
    runner.rule(
        _loader(repo),
        out=json.dumps(
            {
                "primaryUser": "tester",
                "tester": {
                    "cloudDrives": {
                        "replicas": [{"id": None}, {"id": False}, {"id": "Kept"}]
                    }
                },
            }
        ),
    )
    assert _run("--list-replicas") == 0
    assert capsys.readouterr().out == "Kept\n"

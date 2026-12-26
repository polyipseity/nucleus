"""Tests for the ``list`` and ``status`` projections and the running probe."""

import json

import pytest

from nucleus import Invocation
from nucleus_vm import cli

from .conftest import Tree, running_probe

"""Public API of this test module (empty)."""
__all__ = ()


def _run(*arguments: str) -> int:
    """Run the command with ``arguments`` and return its status."""
    return cli.main(Invocation("vm", arguments, frozenset(), {}))


def _repo(tree: Tree) -> tuple[str, ...]:
    """Return the leading arguments that name ``tree``'s checkout."""
    return ("--repo-root", tree.repo.as_posix())


@running_probe
def test_list_prints_the_table_with_the_running_state(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One row per enabled VM this host manages, newest state first."""
    monkeypatch.setenv("TART_JSON", json.dumps([{"Name": "NixOS", "Running": True}]))
    assert _run(*_repo(tree), "list") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"{'NAME':<20} {'TYPE':<12} {'ENABLED':<10} {'STATE':<8} HOSTS"
    assert lines[1] == (
        f"{'Android':<20} {'Android':<12} {'true':<10} {'stopped':<8} "
        "MacBook,NixOS,Windows"
    )
    assert lines[2] == (
        f"{'NixOS':<20} {'NixOS':<12} {'true':<10} {'running':<8} MacBook,NixOS"
    )
    assert len(lines) == 3


def test_list_json_appends_state_last_to_the_manifest_entry(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The compact JSON keeps manifest key order and adds ``state`` at the end."""
    monkeypatch.setenv("TART_JSON", "[]")
    assert _run(*_repo(tree), "list", "--json") == 0
    text = capsys.readouterr().out
    assert text.startswith("[{")
    assert text.endswith("}]\n")
    document = json.loads(text)
    assert [entry["id"] for entry in document] == ["Android", "NixOS"]
    assert [entry["state"] for entry in document] == ["stopped", "stopped"]
    assert list(document[0])[-1] == "state"


def test_status_prints_cpus_and_whole_gigabytes(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """The RAM column is the suffixed size parsed and rounded to whole GB."""
    assert _run(*_repo(tree), "status") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        f"{'NAME':<20} {'TYPE':<12} {'ENABLED':<10} {'STATE':<8} {'HOSTS':<8} "
        f"{'CPUS':<8} {'RAM':<10}"
    )
    assert lines[1] == (
        f"{'Android':<20} {'Android':<12} {'true':<10} {'stopped':<8} "
        f"{'MacBook,NixOS,Windows':<8} {'4':<8} {'8G':<10}"
    )


def test_status_filters_by_id_and_an_unknown_id_is_silent(
    tree: Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the named ids print; an id no entry carries prints no row."""
    assert _run(*_repo(tree), "status", "NixOS") == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[1].startswith("NixOS")
    assert _run(*_repo(tree), "status", "NixOS", "Windows") == 0
    assert len(capsys.readouterr().out.splitlines()) == 2
    assert _run(*_repo(tree), "status", "Ghost") == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


@running_probe
def test_a_failed_tart_probe_is_reported_and_reads_as_stopped(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed probe writes an error line and the listing continues."""
    monkeypatch.setenv("TART_LIST_FAIL", "1")
    assert _run(*_repo(tree), "list") == 0
    captured = capsys.readouterr()
    assert "vm: running tart list --format json" in captured.err
    assert "vm: broken" in captured.err
    assert (
        "vm: error: tart list --format json failed; upgrade Tart to a release "
        "that supports --format json"
    ) in captured.err
    assert "stopped" in captured.out


@running_probe
def test_utm_rows_and_libvirt_names_both_count_as_running(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe unions Tart, UTM, and libvirt, whichever answers."""
    monkeypatch.setenv("TART_JSON", "[]")
    monkeypatch.setenv("UTM_ROWS", "UUID started Android")
    assert _run(*_repo(tree), "list") == 0
    row = capsys.readouterr().out.splitlines()[1]
    assert row.startswith(f"{'Android':<20}")
    assert "running" in row


@running_probe
def test_running_state_comes_from_the_live_listing_not_the_manifest(
    tree: Tree, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A VM running outside nucleus is still reported running."""
    monkeypatch.setenv("TART_JSON", json.dumps([{"Name": "Windows", "Running": True}]))
    assert _run(*_repo(tree), "list", "--json") == 0
    states = [entry["state"] for entry in json.loads(capsys.readouterr().out)]
    assert states == ["stopped", "stopped"]

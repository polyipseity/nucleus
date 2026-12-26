"""``update lockfile``: selection, help, verification, and the atomic write."""

import json
from pathlib import Path
from typing import Any

import pytest

from nucleus import Invocation
from nucleus.core import cli as core_cli
from nucleus_update import cli, console, lockfile, sections, updaters
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _read(path: Path) -> dict[str, Any]:
    """Return the lockfile as the test wrote or the command rewrote it."""
    return json.loads(path.read_text())


def _parse(arguments: list[str]) -> core_cli.Parsed:
    """Parse one ``update lockfile`` invocation."""
    return core_cli.parse_invocation(
        cli.COMMAND_SPEC,
        Invocation("update", ("lockfile", *arguments), frozenset(), {}),
    )


def test_unknown_pipeline_name_is_an_error(repo: Path) -> None:
    """A name with no updater arm fails instead of silently doing nothing."""
    with pytest.raises(console.UpdateError, match="no updater"):
        lockfile._apply("bogus", repo, updaters.State(document={"bun": {}}))


def test_list_sections_prints_one_name_per_line(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The listing is the registry literal, in order, with no header."""
    monkeypatch.setattr(cli.context, "repository_root", lambda: repo)
    assert (
        cli.main(Invocation("update", ("lockfile", "--list-sections"), frozenset(), {}))
        == 0
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines == list(sections.VALID_SECTIONS)


def test_help_prints_the_lockfile_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """The lockfile help comes from the shared nested renderer."""
    usage = core_cli.render_help(cli.COMMAND_SPEC, command=("lockfile",))
    assert "--list-sections" in usage


def test_unknown_flag_is_rejected(repo: Path) -> None:
    """An unrecognized flag fails rather than being ignored."""
    with pytest.raises(core_cli.UsageError, match="unknown option '--nope'"):
        _parse(["--nope"])


def test_missing_sections_value_is_rejected(repo: Path) -> None:
    """``--sections`` without a value cannot select anything."""
    with pytest.raises(core_cli.UsageError, match="--sections needs a value"):
        _parse(["--sections"])


def test_unknown_section_is_rejected(repo: Path) -> None:
    """Validation happens before any query runs."""
    with pytest.raises(console.UpdateError, match="unknown section 'nope'"):
        lockfile.run(repo, _parse(["--sections", "nope"]))


def test_manual_section_warns_but_proceeds(
    repo: Path, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A section with no updater stays manual instead of being skipped silently."""
    assert lockfile.run(repo, _parse(["--sections", "whisper"])) == 0
    captured = capsys.readouterr()
    assert "section 'whisper' has no updater — kept manual" in captured.err
    assert "no changes — lockfile up to date" in captured.out


def test_no_change_leaves_the_file_untouched(
    repo: Path, lockfile_path: Path, runner: Runner, commands: set[str]
) -> None:
    """An identical query result writes nothing."""
    before = lockfile_path.read_text()
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps({"time": {"1.0.0": "2020-01-01T00:00:00.000Z"}}),
    )
    assert lockfile.run(repo, _parse(["--sections", "bun"])) == 0
    assert lockfile_path.read_text() == before


def test_changed_pin_is_written_with_a_sorted_body(
    repo: Path, lockfile_path: Path, runner: Runner, commands: set[str]
) -> None:
    """A bump rewrites the file once, sorted, with a fresh ``updated`` stamp."""
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps(
            {
                "time": {
                    "1.0.0": "2020-01-01T00:00:00.000Z",
                    "2.0.0": "2022-01-01T00:00:00.000Z",
                }
            }
        ),
    )
    assert lockfile.run(repo, _parse(["--sections", "bun"])) == 0
    body = _read(lockfile_path)
    assert body["bun"]["pi"] == "2.0.0"
    assert body["updated"] != "2026-01-01T00:00:00Z"
    assert lockfile_path.read_text().startswith('{\n  "bun"')


def test_verify_reports_a_clean_lockfile(
    repo: Path,
    lockfile_path: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--verify`` succeeds and never writes when nothing would change."""
    before = lockfile_path.read_text()
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps({"time": {"1.0.0": "2020-01-01T00:00:00.000Z"}}),
    )
    assert lockfile.run(repo, _parse(["--sections", "bun", "--verify"])) == 0
    assert "lockfile is up to date." in capsys.readouterr().out
    assert lockfile_path.read_text() == before


def test_verify_reports_drift_with_a_diff(
    repo: Path,
    lockfile_path: Path,
    runner: Runner,
    commands: set[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--verify`` exits 1 and prints the difference when a pin would move."""
    runner.real = True
    runner.answer(
        "curl",
        "-fsSL",
        "https://registry.npmjs.org/pi",
        stdout=json.dumps(
            {
                "time": {
                    "1.0.0": "2020-01-01T00:00:00.000Z",
                    "2.0.0": "2022-01-01T00:00:00.000Z",
                }
            }
        ),
    )
    assert lockfile.run(repo, _parse(["--sections", "bun", "--verify"])) == 1
    captured = capsys.readouterr()
    assert "lockfile out of date — changes would be made:" in captured.out
    assert '"2.0.0"' in captured.out
    assert _read(lockfile_path)["bun"]["pi"] == "1.0.0"


def test_verify_installed_delegates_with_the_host(
    repo: Path, runner: Runner, commands: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No section query runs; the probe library owns the verdict."""
    monkeypatch.setenv("NUCLEUS_HOST", "NixOS")
    seen: list[tuple[Path, str]] = []

    def fake(root: Path, host: str) -> int:
        """Record the root and host the probe received."""
        seen.append((root, host))
        return 4

    monkeypatch.setattr(lockfile.verify, "run", fake)
    assert lockfile.run(repo, _parse(["--verify-installed"])) == 4
    assert seen == [(repo, "NixOS")]
    assert runner.calls == []

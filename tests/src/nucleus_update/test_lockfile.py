"""``update lockfile``: selection, help, verification, and the atomic write."""

import json
from pathlib import Path
from typing import Any

import pytest

from nucleus_update import console, lockfile, sections, updaters
from tests.src.nucleus_update.conftest import Runner

"""Public API of this test module (empty)."""
__all__ = ()


def _read(path: Path) -> dict[str, Any]:
    """Return the lockfile as the test wrote or the command rewrote it."""
    return json.loads(path.read_text())


def test_unknown_pipeline_name_is_an_error(repo: Path) -> None:
    """A name with no updater arm fails instead of silently doing nothing."""
    with pytest.raises(console.UpdateError, match="no updater"):
        lockfile._apply("bogus", repo, updaters.State(document={"bun": {}}))


def test_list_sections_prints_one_name_per_line(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The listing is the registry literal, in order, with no header."""
    assert lockfile.run(repo, ["--list-sections"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == list(sections.VALID_SECTIONS)


def test_help_prints_the_lockfile_usage(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lockfile help is its own usage text, not the update one."""
    assert lockfile.run(repo, ["--help"]) == 0
    captured = capsys.readouterr()
    assert "--list-sections" in captured.out
    assert "update options:" not in captured.out


def test_unknown_flag_is_rejected(repo: Path) -> None:
    """An unrecognized flag fails rather than being ignored."""
    with pytest.raises(console.UpdateError, match="unknown flag: --nope"):
        lockfile.run(repo, ["--nope"])


def test_missing_sections_value_is_rejected(repo: Path) -> None:
    """``--sections`` without a value cannot select anything."""
    with pytest.raises(console.UpdateError, match="--sections needs a value"):
        lockfile.run(repo, ["--sections"])


def test_unknown_section_is_rejected(repo: Path) -> None:
    """Validation happens before any query runs."""
    with pytest.raises(console.UpdateError, match="unknown section 'nope'"):
        lockfile.run(repo, ["--sections", "nope"])


def test_manual_section_warns_but_proceeds(
    repo: Path, commands: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A section with no updater stays manual instead of being skipped silently."""
    assert lockfile.run(repo, ["--sections", "whisper"]) == 0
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
    assert lockfile.run(repo, ["--sections", "bun"]) == 0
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
    assert lockfile.run(repo, ["--sections", "bun"]) == 0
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
    assert lockfile.run(repo, ["--sections", "bun", "--verify"]) == 0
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
    assert lockfile.run(repo, ["--sections", "bun", "--verify"]) == 1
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
    assert lockfile.run(repo, ["--verify-installed"]) == 4
    assert seen == [(repo, "NixOS")]
    assert runner.calls == []

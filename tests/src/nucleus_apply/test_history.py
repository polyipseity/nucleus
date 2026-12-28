"""Tests for the apply history record, its retention, and both renderings."""

import json
import sys
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus_apply import history

"""Public API of this test module (empty)."""
__all__ = ()

"""The field order of the human rendering."""
_FIELDS = (
    "result",
    "phase",
    "appliedAt",
    "host",
    "user",
    "repoRoot",
    "commitHash",
    "branch",
    "detachedHead",
    "appliedCommitTag",
    "lastTagOnBranch",
    "hasUnstaged",
    "hasStaged",
    "hasUntracked",
    "isDirty",
)


@pytest.fixture(name="roots")
def fixture_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the USER root and the HOME config at one temporary tree.

    WHY both home variables: the config lives under ``Path.home()``, which POSIX
    expands from ``HOME`` and ``ntpath`` from ``USERPROFILE``, so a suite that
    set only ``HOME`` wrote to the Windows runner's own profile.
    """
    user_root = tmp_path / "nucleus"
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NUCLEUS_USER_ROOT", str(user_root))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return user_root


"""The record key order of the JSON lines."""
_RECORD_ORDER = (
    "version",
    "appliedAt",
    "result",
    "phase",
    "host",
    "user",
    "repoRoot",
    "commitHash",
    "branch",
    "detachedHead",
    "appliedCommitTag",
    "lastTagOnBranch",
    "hasUnstaged",
    "hasStaged",
    "hasUntracked",
    "isDirty",
)


def _record(result: str, phase: str | None = None, root: Path | None = None) -> None:
    """Append one record against ``root``, or a path git cannot inspect."""
    history.record(
        result,
        phase,
        Path("/nonexistent") if root is None else root,
        "MacBook",
        "admin",
    )


def test_history_path_is_under_the_user_root(roots: Path) -> None:
    """The record lives at ``<USER root>/state/apply/history.jsonl``."""
    assert history.history_path() == roots / "state" / "apply" / "history.jsonl"


def test_record_appends_one_line_with_the_documented_fields(roots: Path) -> None:
    """A record carries every field, in the recorded order."""
    _record("failure", "rebuild")
    lines = history.history_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert tuple(entry) == _RECORD_ORDER
    assert entry["version"] == 1
    assert entry["result"] == "failure"
    assert entry["phase"] == "rebuild"
    assert entry["host"] == "MacBook"


def test_success_records_an_empty_phase(roots: Path) -> None:
    """A success carries an empty phase."""
    _record("success", "")
    entry = history.read_entries()[-1]
    assert entry["phase"] == ""


def test_records_older_than_the_limit_are_dropped(
    roots: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The retention count keeps only the newest records."""
    config = Path.home() / ".local" / "state" / "nucleus"
    config.mkdir(parents=True)
    (config / "config.json").write_text('{"applyHistoryLimit":2}', encoding="utf-8")
    for phase in ("preflight", "rebuild", "post-apply"):
        _record("failure", phase)
    assert [entry["phase"] for entry in history.read_entries()] == [
        "rebuild",
        "post-apply",
    ]


def test_zero_disables_writes(roots: Path, tmp_path: Path) -> None:
    """``applyHistoryLimit`` 0 leaves the file untouched."""
    config = Path.home() / ".local" / "state" / "nucleus"
    config.mkdir(parents=True)
    (config / "config.json").write_text('{"applyHistoryLimit":0}', encoding="utf-8")
    _record("failure", "rebuild")
    assert not history.history_path().exists()


def test_empty_history_prints_the_no_history_line(roots: Path) -> None:
    """No file and an empty file both render the same human line."""
    assert history.latest_human() == "No apply history yet.\n"
    history.history_path().parent.mkdir(parents=True)
    history.history_path().write_text("", encoding="utf-8")
    assert history.latest_human() == "No apply history yet.\n"


def test_json_on_empty_history_is_the_documented_envelope(roots: Path) -> None:
    """``--json`` with no records emits an empty envelope and one newline."""
    assert history.render_json(()) == '{"version":1,"entries":[]}\n'


def test_git_fields_are_read_from_a_real_checkout(roots: Path, tmp_path: Path) -> None:
    """A checkout git can inspect fills the commit and dirty fields."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    stream.run(
        ("git", "init", "-q", str(checkout)),
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.BACKGROUND,
        check=True,
    )
    _record("success", "", checkout)
    entry = history.read_entries()[-1]
    assert entry["detachedHead"] is False
    assert entry["isDirty"] is False
    assert entry["hasUntracked"] is False


def test_history_probe_keeps_live_stderr_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live git probe keeps the No-tags stderr diagnostic visible to the operator."""
    diagnostic = "fatal: No tags can describe anything.\n"
    calls: list[dict[str, object]] = []

    def fake(argv: tuple[str, ...], **options: object) -> process.Completed:
        """Record the probe options and answer the describe failure."""
        calls.append(options)
        return process.Completed(
            argv=argv, returncode=128, stdout="", stderr=diagnostic
        )

    monkeypatch.setattr(history.stream, "run", fake)
    completed = history._git(tmp_path, "describe", "--tags", "--abbrev=0")
    assert completed.stderr == diagnostic
    assert calls[0]["display"] is stream.Display.LIVE
    assert calls[0]["label"] == "history"
    assert calls[0]["check"] is False
    assert calls[0]["out"] is sys.stderr
    assert calls[0]["err"] is sys.stderr
    docstring = history._git.__doc__ or ""
    assert "No tags can describe" in docstring


def test_human_rendering_lists_every_field_in_order(roots: Path) -> None:
    """The newest record prints one ``key: value`` line per field, nulls included."""
    _record("failure", "rebuild")
    text = history.latest_human()
    assert text.endswith("\n")
    assert not text.endswith("\n\n")
    keys = [line.split(":", 1)[0] for line in text.splitlines()]
    assert tuple(keys) == _FIELDS
    assert "commitHash: null" in text
    assert "isDirty: null" in text


def test_multiple_entries_are_newest_first_and_blank_line_separated(
    roots: Path,
) -> None:
    """``--history N`` prints the newest first with one blank line between blocks."""
    _record("failure", "preflight")
    _record("failure", "rebuild")
    text = history.entries_human(2)
    blocks = text.split("\n\n")
    assert len(blocks) == 2
    assert "phase: rebuild" in blocks[0]
    assert "phase: preflight" in blocks[1]
    assert text.endswith("\n")


def test_a_zero_or_negative_count_prints_the_no_history_line(roots: Path) -> None:
    """A count below one selects no records, the same as an empty history file."""
    _record("failure", "rebuild")
    assert history.entries_human(0) == f"{history.NO_HISTORY}\n"
    assert history.entries_human(-1) == f"{history.NO_HISTORY}\n"


def test_a_zero_count_still_reports_a_corrupt_line(roots: Path) -> None:
    """The file is read before the count short-circuits."""
    path = history.history_path()
    path.parent.mkdir(parents=True)
    path.write_text("not json\n", encoding="utf-8")
    with pytest.raises(history.HistoryError, match="line 1"):
        history.entries_human(0)


def test_a_corrupt_line_raises_with_its_line_number(roots: Path) -> None:
    """A line that is not a JSON object names the line it broke on."""
    path = history.history_path()
    path.parent.mkdir(parents=True)
    path.write_text('{"ok":1}\nnot json\n', encoding="utf-8")
    with pytest.raises(history.HistoryError, match="line 2"):
        history.read_entries()


def test_the_retention_limit_is_read_through_the_config_resolver(
    roots: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retention follows ``env.config_path``, not a path this module builds itself."""
    config = tmp_path / "elsewhere" / "config.json"
    config.parent.mkdir()
    config.write_text('{"applyHistoryLimit":7}', encoding="utf-8")
    monkeypatch.setattr(history.env, "config_path", lambda: config)
    assert history.limit() == 7

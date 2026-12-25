"""Tests for step 02 of ``nucleus test``: the analyzer over the tracked tree."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus.core import process, stream
from nucleus.core.process import Completed
from nucleus_test.checks import powershell_lint
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()


def _context(root: Path) -> RunContext:
    """Return the run's context for ``root``."""
    return RunContext(
        number=2,
        label="test[02 powershell-lint-test]",
        repo_root=root,
        wave=root,
        nix_config="",
        quiet=False,
        deadline=None,
        nix_files=(),
    )


def _stub_run(
    monkeypatch: pytest.MonkeyPatch, *results: Completed
) -> list[tuple[str, ...]]:
    """Replace ``process.run`` with a recorder that replays ``results`` in order."""
    calls: list[tuple[str, ...]] = []
    queue = list(results)

    def fake_run(
        argv: Sequence[str],
        **_options: Mapping[str, str] | Path | float | bool | None,
    ) -> Completed:
        """Record ``argv`` and return the next prepared result."""
        recorded = tuple(argv)
        calls.append(recorded)
        result = queue.pop(0)
        return Completed(
            argv=recorded,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    monkeypatch.setattr(process, "run", fake_run)
    monkeypatch.setattr(stream, "run", fake_run)
    return calls


def test_the_analyser_runs_over_the_tracked_files_with_the_test_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The step lists the tracked tree and analyzes it with the test settings."""
    for name in ("a.ps1", "b.ps1"):
        (tmp_path / name).write_text("", encoding="utf-8")
    calls = _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="a.ps1\nb.ps1\n", stderr=""),
        Completed(argv=(), returncode=0, stdout="[]", stderr=""),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 0
    assert calls[0] == (
        "git",
        "-C",
        str(tmp_path),
        "ls-files",
        "--",
        "*.ps1",
        "*.ps1.in",
    )
    assert calls[1][:5] == (
        "pwsh",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-File",
    )
    assert Path(calls[1][5]).name == "pssa.ps1"
    assert not Path(calls[1][5]).exists()
    assert calls[1][6:8] == (
        "-Settings",
        str(tmp_path / "scripts/test-PSScriptAnalyzerSettings.psd1"),
    )
    assert calls[1][-2:] == (str(tmp_path / "a.ps1"), str(tmp_path / "b.ps1"))


def test_a_finding_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A diagnostic from the analyzer is reported and fails the step."""
    script = tmp_path / "a.ps1"
    script.write_text("", encoding="utf-8")
    # WHY the encoder: the analyzer prints this with PowerShell's ConvertTo-Json,
    # which escapes a Windows path's backslashes; a hand-built string would be
    # invalid JSON there and the step would report a parse failure instead.
    payload = json.dumps(
        [
            {
                "ScriptPath": str(script),
                "Line": 3,
                "Column": 2,
                "Severity": "Warning",
                "Message": "Use approved verbs",
            }
        ]
    )
    _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="a.ps1\n", stderr=""),
        Completed(argv=(), returncode=0, stdout=payload, stderr=""),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 1


def test_a_failed_engine_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A worker that never analyzed fails the step with its own message."""
    (tmp_path / "a.ps1").write_text("", encoding="utf-8")
    _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="a.ps1\n", stderr=""),
        Completed(
            argv=(),
            returncode=1,
            stdout="",
            stderr="pssa: error: PSScriptAnalyzer module is required\n",
        ),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 1


def test_a_git_failure_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed tracked-file listing is an error, never an empty tree."""
    _stub_run(
        monkeypatch,
        Completed(
            argv=(), returncode=128, stdout="", stderr="fatal: not a git repository\n"
        ),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 1


def test_a_malformed_payload_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A payload outside the documented shape is an error, not a clean run."""
    (tmp_path / "a.ps1").write_text("", encoding="utf-8")
    _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="a.ps1\n", stderr=""),
        Completed(argv=(), returncode=0, stdout='{"ScriptPath":"a.ps1"}', stderr=""),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 1


def test_the_step_reports_without_section_markers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step has no section markers; its lines carry the step source label."""
    (tmp_path / "a.ps1").write_text("", encoding="utf-8")
    _stub_run(
        monkeypatch,
        Completed(argv=(), returncode=0, stdout="a.ps1\n", stderr=""),
        Completed(argv=(), returncode=0, stdout="[]", stderr=""),
    )

    powershell_lint.run(_context(tmp_path), ())

    out = capsys.readouterr().out
    assert "---" not in out
    assert out == (
        "test[02 powershell-lint-test]: PowerShell lint check passed for 1 files.\n"
    )

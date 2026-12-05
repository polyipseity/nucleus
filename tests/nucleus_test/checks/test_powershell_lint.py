"""Tests for step 02: the analyser runs alone, from the test settings file."""

from pathlib import Path

import pytest

from nucleus.core.process import Completed
from nucleus_test.checks import powershell_lint
from nucleus_test.registration import RunContext

"""Public API of this test module (empty)."""
__all__ = ()


def _context(root: Path) -> RunContext:
    """Return the run's context for ``root``."""
    return RunContext(
        number=2,
        step_id="powershell-lint-test",
        repo_root=root,
        wave=root,
        nix_config="",
        has_args=False,
        quiet=False,
        deadline=None,
        nix_files=(),
    )


def test_the_analyser_runs_with_the_test_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The step asks the driver for PSSA only, against the test settings file."""
    seen: list[tuple[str, ...]] = []

    def fake_call(
        _context: RunContext, argv: tuple[str, ...], **_options: object
    ) -> Completed:
        """Record the child and answer as a clean run does."""
        seen.append(argv)
        return Completed(argv=argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(powershell_lint, "call", fake_call)

    assert powershell_lint.run(_context(tmp_path), ()) == 0
    assert seen == [
        (
            "pwsh",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(tmp_path / "src/scripts/checks/check-pwsh.ps1"),
            "-OnlyStep",
            "PSSA",
            "-Settings",
            str(tmp_path / "scripts/test-PSScriptAnalyzerSettings.psd1"),
        )
    ]


def test_a_finding_fails_the_step(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The analyser's exit status is the step's, and its finding is passed through."""
    monkeypatch.setattr(
        powershell_lint,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=1, stdout="", stderr="Rule: fix me\n"
        ),
    )

    assert powershell_lint.run(_context(tmp_path), ()) == 1


def test_the_section_lines_frame_the_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step opens and closes a section, so a long finding list is attributable."""
    monkeypatch.setattr(
        powershell_lint,
        "call",
        lambda *_args, **_options: Completed(
            argv=(), returncode=0, stdout="clean\n", stderr=""
        ),
    )

    powershell_lint.run(_context(tmp_path), ())

    out = capsys.readouterr().out
    assert out.startswith("test: --- PSScriptAnalyzer lint")
    assert out.endswith("clean\ntest: --- end PSScriptAnalyzer lint ---\n")

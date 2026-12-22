"""Behaviour of ``verify-archiving-stack``."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from nucleus import Invocation
from nucleus.core import process
from nucleus_packages import archiving, main

"""Public API of this test module (empty)."""
__all__ = ()


def _invoke(argv: Sequence[str]) -> int:
    """Run the package dispatcher over ``argv`` as a top-level invocation."""
    return main(Invocation("packages", tuple(argv), frozenset(), {}))


def _capture(
    monkeypatch: pytest.MonkeyPatch,
    results: Mapping[tuple[str, ...], process.Completed] | None = None,
) -> list[tuple[str, ...]]:
    """Replace ``process.run`` with a recorder and return its call log."""
    calls: list[tuple[str, ...]] = []
    answers = {} if results is None else dict(results)

    def fake(
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        check: bool = True,
    ) -> process.Completed:
        """Record one call and answer with the canned result for its argv."""
        del env, check
        call = tuple(argv)
        calls.append(call)
        return answers.get(call, process.Completed(call, 0, "", ""))

    monkeypatch.setattr(process, "run", fake)
    return calls


def _binary(root: Path) -> str:
    """Create an executable stand-in for the 7z store binary."""
    path = root / "7z"
    path.write_text("")
    path.chmod(0o755)
    return str(path)


def _keka(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Point the Keka lookup at ``path`` so the host's own install is not read."""
    monkeypatch.setattr(archiving, "_KEKA", str(path))


def test_a_missing_binary_is_a_warning_not_a_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Archiving is a convenience, so a missing piece must not fail the activation."""
    _keka(monkeypatch, tmp_path / "Keka.app")
    calls = _capture(monkeypatch)

    assert _invoke(("verify-archiving-stack", "/nix/store/none/7z")) == 0
    assert calls == []
    assert "7z binary not found at /nix/store/none/7z" in capsys.readouterr().err


def test_a_binary_that_cannot_run_its_help_is_warned_about(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An executable that fails its own probe is a broken archive handler."""
    seven_zip = _binary(tmp_path)
    _keka(monkeypatch, tmp_path / "Keka.app")
    calls = _capture(
        monkeypatch,
        {(seven_zip, "--help"): process.Completed((seven_zip, "--help"), 1, "", "")},
    )

    assert _invoke(("verify-archiving-stack", seven_zip)) == 0
    assert calls == [(seven_zip, "--help")]
    assert "7z exists but --help failed" in capsys.readouterr().err


def test_a_missing_keka_is_warned_about(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GUI archiving depends on the application bundle being installed."""
    seven_zip = _binary(tmp_path)
    _keka(monkeypatch, tmp_path / "Keka.app")
    _capture(monkeypatch)

    assert _invoke(("verify-archiving-stack", seven_zip)) == 0
    assert "Keka.app not found" in capsys.readouterr().err


def test_a_complete_stack_reports_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The quiet path is the converged one."""
    seven_zip = _binary(tmp_path)
    keka = tmp_path / "Keka.app"
    keka.mkdir()
    _keka(monkeypatch, keka)
    _capture(monkeypatch)

    assert _invoke(("verify-archiving-stack", seven_zip)) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_a_bare_call_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    """The 7z store path is the whole contract."""
    assert _invoke(("verify-archiving-stack",)) == 1
    assert "usage: verify-archiving-stack" in capsys.readouterr().err

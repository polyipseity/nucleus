"""Tests for the shared phase and step frame in ``nucleus.core.frames``."""

import io
import sys
from collections.abc import Sequence
from typing import override

import pytest

from nucleus.core import frames, output
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress

"""Public API of this test module (empty)."""
__all__ = ()

"""The phase identity the frame tests print."""
_APPLY = Identity("apply", "apply")

"""The step identity the frame tests print."""
_SWITCH = Identity("switch", "switch configuration")

"""The step identity a failed step prints."""
_JELLYFIN = Identity("jellyfin", "Jellyfin")


class FakeClock:
    """A monotonic clock that returns the scripted readings in order."""

    def __init__(self, readings: Sequence[float]) -> None:
        """Keep the readings and start before the first one."""
        self._readings = iter(readings)
        self._last = 0.0

    def __call__(self) -> float:
        """Return the next scripted reading, repeating the last when exhausted."""
        self._last = next(self._readings, self._last)
        return self._last


def test_a_phase_prints_a_rule_start_and_elapsed_result(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A phase prints its rule and start line, then its elapsed result."""
    clock = FakeClock([10.0, 11.2])
    monkeypatch.setattr(frames.time, "monotonic", clock)
    with frames.Phase(Identity("apply", "apply"), "switching host configuration"):
        pass
    out = capsys.readouterr().out
    assert "apply" in out.splitlines()[0]
    assert out.splitlines()[1].endswith("apply: switching host configuration")
    assert out.splitlines()[-1].endswith("apply done in 1.2s")


def test_a_step_prints_its_elapsed_result_and_uses_the_step_label(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A running step labels the progress row and prints its elapsed result."""
    progress = Progress(Identity("apply", "apply"), live=True)
    with frames.Step(Identity("switch", "switch configuration"), progress):
        assert progress.label() == "switch configuration"
    assert "switch configuration done in" in capsys.readouterr().out


def test_a_failed_step_prints_a_cross_and_does_not_duplicate_detail(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed step prints one cross result line without repeating the detail."""
    with (
        pytest.raises(frames.StepFailure),
        frames.Step(Identity("jellyfin", "Jellyfin"), suppress=False) as step,
    ):
        step.fail()
    assert "Jellyfin failed after" in capsys.readouterr().out


def test_a_step_failure_carries_its_detail_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failure detail replaces the elapsed failure text instead of repeating it."""
    with (
        pytest.raises(frames.StepFailure) as caught,
        frames.Step(_JELLYFIN) as step,
    ):
        step.fail("cannot sign in as operator")
    assert caught.value.detail == "cannot sign in as operator"
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "✗ Jellyfin cannot sign in as operator"


def test_a_suppressed_step_failure_prints_its_result_and_returns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A step that suppresses its own failure prints the cross and lets the caller go on."""
    with frames.Step(_JELLYFIN, suppress=True) as step:
        step.fail()
    assert "✗ Jellyfin failed after" in capsys.readouterr().out


def test_a_suppressed_step_still_propagates_other_exceptions(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Suppression covers only ``StepFailure``; another exception prints its cross and raises."""
    with (
        pytest.raises(RuntimeError, match="boom"),
        frames.Step(_JELLYFIN, suppress=True),
    ):
        raise RuntimeError("boom")
    assert "✗ Jellyfin failed after" in capsys.readouterr().out


def test_a_phase_adopts_the_callers_progress_and_closes_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A phase given a progress returns and closes that same progress."""
    progress = Progress(_APPLY)
    with frames.Phase(_APPLY, "switching host configuration", progress) as entered:
        assert entered is progress
        assert progress.closed is False
    assert progress.closed is True
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"{'━' * 36} apply {'━' * 37}"
    assert out.splitlines()[-1].startswith("✓ apply done in ")


def test_a_failed_phase_prints_a_cross_and_propagates(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A phase whose body raises prints its cross result and re-raises."""
    with pytest.raises(RuntimeError, match="boom"), frames.Phase(_APPLY, "switching"):
        raise RuntimeError("boom")
    assert "✗ apply failed after" in capsys.readouterr().out


def test_a_step_reports_a_failure_without_progress(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A step with no progress still prints its result line."""
    with frames.Step(_SWITCH, suppress=True) as step:
        step.fail()
    assert "✗ switch configuration failed after" in capsys.readouterr().out


class _Terminal(io.StringIO):
    """A text buffer that reports itself as a terminal."""

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True


def test_a_step_exit_erases_an_stderr_transient_row(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step result erases any transient row left on the error sink."""
    err = _Terminal()
    monkeypatch.setattr(sys, "stderr", err)
    output.transient(
        err,
        _SWITCH.name,
        "building",
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        columns=80,
        glyphs=output.UTF8_GLYPHS,
        elapsed=0.0,
        age=None,
        frame=0,
    )
    assert output.has_transient(err)
    with frames.Step(_SWITCH):
        pass
    assert not output.has_transient(err)
    assert err.getvalue().endswith("\r\x1b[K")
    assert "switch configuration done in" in capsys.readouterr().out

"""Tests for the apply console palette routing."""

import pytest

from nucleus.core import output
from nucleus_apply import console
from nucleus_apply.console import ApplyError

"""Public API of this test module (empty)."""
__all__ = ()


def _clear_color(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear colour environment variables so each test controls them."""
    for name in ("NO_COLOR", "CLICOLOR_FORCE", "FORCE_COLOR", "TERM"):
        monkeypatch.delenv(name, raising=False)


def test_errors_are_red_under_force_color(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A forced-colour error carries a bold label and red level marker."""
    _clear_color(monkeypatch)
    monkeypatch.setenv("FORCE_COLOR", "1")
    with pytest.raises(ApplyError):
        console.error("bad thing")
    err = capsys.readouterr().err
    assert "\x1b[1mapply" in err
    assert "\x1b[31merror" in err
    assert err.endswith("bad thing\n")


def test_warnings_are_yellow_under_force_color(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A forced-colour warning carries a bold label and yellow level marker."""
    _clear_color(monkeypatch)
    monkeypatch.setenv("FORCE_COLOR", "1")
    console.warn("careful")
    err = capsys.readouterr().err
    assert "\x1b[1mapply" in err
    assert "\x1b[33mwarning" in err


@pytest.mark.parametrize("message", ("", " ", "\t\n "))
def test_apply_error_rejects_empty_message(message: str) -> None:
    """An empty or whitespace-only message cannot reach any failure summary."""
    with pytest.raises(ValueError, match="empty"):
        ApplyError(message)


def test_redirected_streams_are_plain_without_force_color(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Captured non-terminal streams carry no escapes without a force variable."""
    _clear_color(monkeypatch)
    console.warn("careful")
    err = capsys.readouterr().err
    assert err == "apply: warning: careful\n"
    assert "\x1b[" not in err


def test_force_color_beats_a_redirected_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FORCE_COLOR enables colour for explicit non-terminal sinks."""
    _clear_color(monkeypatch)
    monkeypatch.setenv("FORCE_COLOR", "1")
    palette = output.palette_for(_Sink(), _Sink())
    assert palette.stdout_enabled
    assert palette.stderr_enabled


class _Sink:
    """A non-terminal sink for palette detection."""

    def isatty(self) -> bool:
        """Report not-a-terminal."""
        return False

"""Behavioural tests for the step reporter's console writes."""

import io
import sys

import pytest

from nucleus.core.output import Palette
from nucleus.core.steps.registry import Outcome, Status, Step
from nucleus.core.steps.report import Reporter, prepare_label

"""Public API of this test module (empty)."""
__all__ = ()

"""The palette these tests paint with, which adds no escapes and so no non-ASCII."""
_PLAIN = Palette(stdout_enabled=False, stderr_enabled=False)


def test_prepare_label_names_the_command_prepare_scope() -> None:
    """The prepare probe label is the command name followed by ``[prepare]``."""
    assert prepare_label("test") == "test[prepare]"
    assert prepare_label("check") == "check[prepare]"


def _outcome(status: Status) -> Outcome[None]:
    """Return one step's verdict at ``status``, taking a known time."""

    def body(_context: None, _paths: tuple[str, ...]) -> int:
        """Report success, which no test here reads."""
        return 0

    step = Step(number=3, name="Script tests", run=body)
    return Outcome(step=step, status=status, detail="", seconds=1.5)


def _console(encoding: str) -> tuple[io.BytesIO, io.TextIOWrapper]:
    """Return a byte buffer and a text stream over it at ``encoding``."""
    buffer = io.BytesIO()
    return buffer, io.TextIOWrapper(buffer, encoding=encoding, newline="")


def test_a_passing_row_reaches_a_console_that_cannot_encode_its_glyph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check mark reaches a cp1252 stdout as ``?`` instead of raising.

    WHY the encoding is pinned here: the Windows runner's stdout is cp1252 and
    the row raised there, while this host's UTF-8 stdout would let a raw write
    pass. The console is the subject of the test, so it never comes from the
    host.
    """
    buffer, console = _console("cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    Reporter("check").row(_outcome(Status.PASS), _PLAIN)
    console.flush()
    written = buffer.getvalue().decode("cp1252")
    assert "?" in written
    assert "\u2713" not in written


def test_a_failing_row_reaches_a_console_that_cannot_encode_its_glyph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cross mark reaches the same console as ``?``, so a failure row prints too."""
    buffer, console = _console("cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    Reporter("check").row(_outcome(Status.FAIL), _PLAIN)
    console.flush()
    written = buffer.getvalue().decode("cp1252")
    assert "?" in written
    assert "\u2717" not in written

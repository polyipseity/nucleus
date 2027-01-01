"""Tests for the shared hidden-stage progress state in ``nucleus.core.progress``."""

import pytest

from nucleus.core import output
from nucleus.core.identity import Identity
from nucleus.core.progress import DEFAULT_PROGRESS_SECONDS, Progress

"""Public API of this test module (empty)."""
__all__ = ()

"""The stage identity the rows and heartbeats name."""
_IDENTITY = Identity("rebuild", "rebuild")

"""The step identity a running step switches the rows and heartbeats to."""
_SWITCH = Identity("switch", "switch configuration")

"""A palette that carries no escape on either stream."""
_PLAIN = output.Palette(stdout_enabled=False, stderr_enabled=False)


class _Clock:
    """A monotonic clock the test advances by hand."""

    def __init__(self) -> None:
        """Start at zero."""
        self._now = 0.0

    def monotonic(self) -> float:
        """Return the current reading."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move the clock forward by ``seconds``."""
        self._now += seconds


def test_progress_starts_with_the_default_interval() -> None:
    """A stage that names no interval heartbeats every fifteen seconds."""
    assert DEFAULT_PROGRESS_SECONDS == 15.0
    assert Progress(_IDENTITY).interval == DEFAULT_PROGRESS_SECONDS


@pytest.mark.parametrize("interval", (0.0, -1.0))
def test_progress_refuses_a_non_positive_interval(interval: float) -> None:
    """A zero or negative heartbeat interval is a caller mistake."""
    with pytest.raises(ValueError, match="progress interval must be positive"):
        Progress(_IDENTITY, interval=interval)


def test_progress_elapsed_tracks_the_clock_and_age_is_absent_before_output() -> None:
    """The row timer runs from the start, while the age waits for child output."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    clock.advance(5.0)
    assert progress.elapsed() == 5.0
    assert progress.age() is None
    assert progress.newest() == ""


def test_note_records_the_newest_line_and_its_time() -> None:
    """A complete child line becomes the newest text and resets the age."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    clock.advance(3.0)
    progress.note("building")
    assert progress.newest() == "building"
    assert progress.age() == 0.0
    clock.advance(2.0)
    assert progress.age() == 2.0


def test_raw_records_partial_output_without_losing_the_newest_line() -> None:
    """Raw bytes count as output and an empty chunk keeps the newest text."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    progress.raw("part")
    assert progress.age() == 0.0
    assert progress.newest() == "part"
    clock.advance(1.0)
    progress.raw("")
    assert progress.age() == 0.0
    assert progress.newest() == "part"


def test_due_heartbeat_reports_no_output_yet() -> None:
    """A silent child's first heartbeat names that it produced no output."""
    clock = _Clock()
    progress = Progress(_IDENTITY, interval=60.0, clock=clock.monotonic)
    assert progress.due_heartbeat() is None
    clock.advance(60.0)
    assert progress.due_heartbeat() == "1m00s, no output yet"
    assert progress.due_heartbeat() is None


def test_due_heartbeat_reports_the_last_output_age() -> None:
    """Each due heartbeat reports the elapsed stage time and the output age."""
    clock = _Clock()
    progress = Progress(_IDENTITY, interval=60.0, clock=clock.monotonic)
    progress.note("building")
    clock.advance(60.0)
    assert progress.due_heartbeat() == "1m00s, last output 1m00s ago"
    clock.advance(60.0)
    assert progress.due_heartbeat() == "2m00s, last output 2m00s ago"
    assert progress.due_heartbeat() is None


def test_row_renders_the_identity_elapsed_age_and_newest_line() -> None:
    """The row uses the shared progress formatter for the stage's state."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    progress.note("building")
    clock.advance(120.0)
    assert (
        progress.row(
            paint=_PLAIN,
            columns=80,
            glyphs=output.UTF8_GLYPHS,
            frame=0,
        )
        == "⠋ rebuild  2m00s  last output 2m00s ago  building"
    )


def test_enter_step_names_the_row_and_restarts_the_step_timer() -> None:
    """Entering a step moves the label and the elapsed time onto that step."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    clock.advance(7.0)
    assert progress.label() == "rebuild"
    assert progress.step_elapsed() == 7.0
    assert progress.elapsed_for_label() == 7.0
    progress.enter_step(_SWITCH)
    assert progress.label() == "switch configuration"
    assert progress.step_elapsed() == 0.0
    assert progress.elapsed_for_label() == 0.0
    clock.advance(3.0)
    assert progress.step_elapsed() == 3.0
    assert progress.elapsed() == 10.0


def test_leave_step_returns_the_label_and_elapsed_to_the_stage() -> None:
    """Leaving a step restores the stage's name and its own elapsed time."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    clock.advance(4.0)
    progress.enter_step(_SWITCH)
    clock.advance(1.0)
    progress.leave_step()
    assert progress.label() == "rebuild"
    assert progress.step_elapsed() == 5.0
    assert progress.elapsed_for_label() == 5.0


def test_the_row_and_heartbeat_use_the_step_display_name() -> None:
    """A running step names both the row and the heartbeat, with the step's time."""
    clock = _Clock()
    progress = Progress(_IDENTITY, interval=15.0, clock=clock.monotonic)
    clock.advance(30.0)
    progress.enter_step(_SWITCH)
    clock.advance(60.0)
    assert (
        progress.row(
            paint=_PLAIN,
            columns=80,
            glyphs=output.UTF8_GLYPHS,
            frame=0,
        )
        == "⠋ switch configuration  1m00s  no output yet"
    )
    assert progress.due_heartbeat() == "1m00s, no output yet"


def test_the_row_shows_the_step_elapsed_alongside_the_output_age() -> None:
    """The row's elapsed follows the step while the age stays the child's last output."""
    clock = _Clock()
    progress = Progress(_IDENTITY, clock=clock.monotonic)
    progress.enter_step(_SWITCH)
    progress.note("building")
    clock.advance(13.0)
    assert (
        progress.row(
            paint=_PLAIN,
            columns=80,
            glyphs=output.UTF8_GLYPHS,
            frame=0,
        )
        == "⠋ switch configuration  13s  last output 13s ago  building"
    )


def test_live_is_an_opt_in_for_a_visible_stage() -> None:
    """A stage keeps the row for its hidden children unless it opts into ``live``."""
    assert Progress(_IDENTITY).live is False
    assert Progress(_IDENTITY, live=True).live is True


def test_close_marks_the_progress_closed() -> None:
    """A closed stage progress reports itself closed so later children draw nothing."""
    progress = Progress(_IDENTITY)
    assert progress.closed is False
    progress.close()
    assert progress.closed is True

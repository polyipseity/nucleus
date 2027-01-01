"""Tests for the shared hidden-stage progress state in ``nucleus.core.progress``."""

import pytest

from nucleus.core import output
from nucleus.core.identity import Identity
from nucleus.core.progress import DEFAULT_PROGRESS_SECONDS, Progress

"""Public API of this test module (empty)."""
__all__ = ()

"""The stage identity the rows and heartbeats name."""
_IDENTITY = Identity("rebuild", "rebuild")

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
    """A stage that names no interval heartbeats once per minute."""
    assert DEFAULT_PROGRESS_SECONDS == 60.0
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
    assert progress.due_heartbeat() == "still running, 1m00s, no output yet"
    assert progress.due_heartbeat() is None


def test_due_heartbeat_reports_the_last_output_age() -> None:
    """Each due heartbeat reports the elapsed stage time and the output age."""
    clock = _Clock()
    progress = Progress(_IDENTITY, interval=60.0, clock=clock.monotonic)
    progress.note("building")
    clock.advance(60.0)
    assert progress.due_heartbeat() == ("still running, 1m00s, last output 1m00s ago")
    clock.advance(60.0)
    assert progress.due_heartbeat() == ("still running, 2m00s, last output 2m00s ago")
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


def test_close_marks_the_progress_closed() -> None:
    """A closed stage progress reports itself closed so later children draw nothing."""
    progress = Progress(_IDENTITY)
    assert progress.closed is False
    progress.close()
    assert progress.closed is True

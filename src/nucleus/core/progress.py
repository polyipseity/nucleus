"""The one progress row and heartbeat state a hidden stage shares with every child.

:class:`Progress` owns the stage's identity, its start time, the latest child
output, the newest line the transient row shows, and the next heartbeat
deadline. It writes nothing: :func:`nucleus.core.stream.run` adopts a caller's
``Progress`` for a child's lifetime and renders the row and the heartbeat
through :mod:`nucleus.core.output`, while the apply stage frame opens one per
stage so every step inside the stage shares the same state.
"""

import threading
import time
from collections.abc import Callable

from nucleus.core import output
from nucleus.core.identity import Identity

"""Public API of this module."""
__all__ = ("DEFAULT_PROGRESS_SECONDS", "POLL_SECONDS", "Activity", "Progress")

"""The heartbeat interval a stage uses when it names none, in seconds."""
DEFAULT_PROGRESS_SECONDS = 60.0

"""How often the observing thread polls a child and its watch, in seconds."""
POLL_SECONDS = 0.02


class Activity:
    """The most recent child output: when it arrived and its newest text."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Record the start time until the first output arrives."""
        self._lock = threading.Lock()
        self._clock = time.monotonic if clock is None else clock
        self._at = self._clock()
        self._text = ""
        self._seen = False

    def note(self, text: str) -> None:
        """Record ``text`` as the newest complete child output at the current time."""
        with self._lock:
            self._at = self._clock()
            self._text = text
            self._seen = True

    def raw(self, text: str) -> None:
        """Record raw child output that arrived without a complete line."""
        with self._lock:
            self._at = self._clock()
            if text:
                self._text = text
            self._seen = True

    def age(self) -> float:
        """Return how many seconds passed since the latest output or the start."""
        with self._lock:
            return self._clock() - self._at

    def text(self) -> str:
        """Return the newest child text, empty before any arrived."""
        with self._lock:
            return self._text

    def seen(self) -> bool:
        """Return whether the child produced any output, complete line or not."""
        with self._lock:
            return self._seen


class Progress:
    """The transient row and heartbeat state of one stage and its children."""

    def __init__(
        self,
        identity: Identity,
        *,
        interval: float = DEFAULT_PROGRESS_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Start the stage timer and its first heartbeat one ``interval`` from now.

        Raises:
            ValueError: When ``interval`` is not positive, because a zero or
                negative heartbeat would print a line on every poll.
        """
        if interval <= 0:
            raise ValueError("progress interval must be positive")
        self.identity = identity
        self.interval = interval
        self._clock = clock
        self._activity = Activity(clock=clock)
        self._started_at = clock()
        self._next_heartbeat = self._started_at + interval
        self._closed = False

    @property
    def closed(self) -> bool:
        """Whether the stage that owns this progress has ended."""
        return self._closed

    def close(self) -> None:
        """Mark the stage over so a later child draws no row and no heartbeat."""
        self._closed = True

    def note(self, text: str) -> None:
        """Record ``text`` as the newest complete child line."""
        self._activity.note(text)

    def raw(self, text: str) -> None:
        """Record raw child output that arrived without a complete line."""
        self._activity.raw(text)

    def elapsed(self) -> float:
        """Return how many seconds passed since the stage started."""
        return self._clock() - self._started_at

    def age(self) -> float | None:
        """Return the seconds since the latest child output, or ``None`` before any."""
        if not self._activity.seen():
            return None
        return self._activity.age()

    def newest(self) -> str:
        """Return the newest child text the row shows."""
        return self._activity.text()

    def row(
        self,
        *,
        paint: output.Palette,
        columns: int,
        glyphs: output.Glyphs,
        frame: int,
    ) -> str:
        """Return the rendered transient row for the stage's current state."""
        return output.format_progress(
            self.identity,
            elapsed=self.elapsed(),
            age=self.age(),
            newest=self._activity.text(),
            frame=frame,
            paint=paint,
            glyphs=glyphs,
            columns=columns,
        )

    def due_heartbeat(self) -> str | None:
        """Return the heartbeat message when its deadline passed, and schedule the next."""
        now = self._clock()
        if now < self._next_heartbeat:
            return None
        last = (
            f"last output {output.duration(self._activity.age())} ago"
            if self._activity.seen()
            else "no output yet"
        )
        # WHY from the current read: catching up from the missed deadline emits
        # one line per poll after a suspended host resumes.
        self._next_heartbeat = now + self.interval
        return f"still running, {output.duration(now - self._started_at)}, {last}"

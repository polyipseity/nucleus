"""Shared phase and step frames for the commands that print elapsed results.

A :class:`Phase` opens with a full-width rule and a start line on stdout, owns one
:class:`nucleus.core.progress.Progress` every child in the phase shares, and
closes with its tick or cross result line. A :class:`Step` names itself on the
phase's progress while it runs and prints its own elapsed result line.
"""

import sys
import time
from types import TracebackType
from typing import NoReturn, Self

from nucleus.core import output
from nucleus.core.identity import Identity
from nucleus.core.progress import Progress

"""Public API of this module."""
__all__ = ("Phase", "Step", "StepFailure")


class StepFailure(Exception):
    """A step that failed with the detail its result line prints once."""

    def __init__(self, detail: str = "") -> None:
        """Hold the failure detail; an empty detail prints the elapsed failure text."""
        super().__init__(detail)
        self.detail = detail


class Phase:
    """Print one phase's rule, start line, and elapsed result around its body."""

    def __init__(
        self, identity: Identity, message: str, progress: Progress | None = None
    ) -> None:
        """Keep the phase identity, its start message, and any caller's progress."""
        self._identity = identity
        self._message = message
        self._progress = progress
        self._started = 0.0

    def __enter__(self) -> Progress:
        """Print the phase frame and return the progress its children share."""
        out = sys.stdout
        output.write_rule(out, self._identity, paint=output.palette())
        _say(self._message, label=self._identity.name)
        self._started = time.monotonic()
        if self._progress is None:
            self._progress = Progress(self._identity)
        return self._progress

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        """Clear the transient row, close progress, and write the phase result line."""
        if output.has_transient(sys.stderr):
            output.clear_transient(sys.stderr)
        if self._progress is not None:
            self._progress.close()
        _result(
            self._identity,
            ok=exc_type is None,
            elapsed=time.monotonic() - self._started,
        )


class Step:
    """Name one running step on the phase progress and print its elapsed result."""

    def __init__(
        self,
        identity: Identity,
        progress: Progress | None = None,
        *,
        suppress: bool = False,
    ) -> None:
        """Keep the step identity, the shared progress, and the suppression policy."""
        self._identity = identity
        self._progress = progress
        self._suppress = suppress
        self._started = 0.0

    def __enter__(self) -> Self:
        """Start the step's own timer and name it on the shared progress."""
        self._started = time.monotonic()
        if self._progress is not None:
            self._progress.enter_step(self._identity)
        return self

    def fail(self, detail: str = "") -> NoReturn:
        """Raise a step failure whose detail the result line prints once.

        Raises:
            StepFailure: Always, so the step's frame reports the failure.
        """
        raise StepFailure(detail)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> bool:
        """Print the step result, suppress a named failure when asked, and propagate the rest."""
        elapsed = time.monotonic() - self._started
        if self._progress is not None:
            self._progress.leave_step()
        if output.has_transient(sys.stderr):
            output.clear_transient(sys.stderr)
        detail = exc.detail if isinstance(exc, StepFailure) else ""
        _result(
            self._identity,
            ok=exc_type is None,
            elapsed=elapsed,
            detail=detail,
        )
        return self._suppress and isinstance(exc, StepFailure)


def _result(identity: Identity, *, ok: bool, elapsed: float, detail: str = "") -> None:
    """Write one phase or step result line to stdout."""
    out = sys.stdout
    output.write_line(
        out,
        output.format_result(
            identity,
            ok=ok,
            elapsed=elapsed,
            detail=detail,
            paint=output.palette(),
            glyphs=output.glyphs_for(out),
        )
        + "\n",
    )


def _say(message: str, *, label: str) -> None:
    """Write one unlevelled start line under ``label`` through the shared writer."""
    output.emit(
        label,
        message,
        level=None,
        palette=output.palette(),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )

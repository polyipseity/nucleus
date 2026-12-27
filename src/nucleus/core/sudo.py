"""Keeping one sudo ticket alive through one interactive process session.

``SudoSession`` prompts once with a live ``sudo -v`` over the inherited terminal
when stdin and stderr are terminals, then refreshes the tty-keyed ticket with a
hidden ``sudo -n -v`` on a daemon thread in this process. A noninteractive
invocation never prompts and verifies that an existing ticket can support the
hidden refresh.
"""

import shlex
import sys
import threading

from nucleus.core import process, stream

"""Public API of this module."""
__all__ = ("SudoAuthError", "SudoSession", "is_interactive")

"""How often the refresher renews the ticket, in seconds."""
_REFRESH_SECONDS = 55.0

"""The noninteractive prefix every later privileged command carries."""
_PREFIX = ("sudo", "-n")


class SudoAuthError(Exception):
    """Sudo authentication could not be obtained or kept alive."""


def is_interactive() -> bool:
    """Return whether this invocation has a terminal for a sudo prompt."""
    return bool(sys.stdin.isatty()) and bool(sys.stderr.isatty())


class SudoSession:
    """Keep one sudo timestamp alive through one process session."""

    def __init__(
        self, *, interactive: bool, interval: float = _REFRESH_SECONDS
    ) -> None:
        """Hold the prompt choice, refresh interval, and unstarted state."""
        self._interactive = interactive
        self._interval = interval
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._failure: process.Completed | None = None
        self._failure_reason: str | None = None
        self._start_failure: str | None = None
        self._report: stream.Report | None = None
        self._stage = "preflight"

    @property
    def prefix(self) -> tuple[str, ...]:
        """Return the noninteractive sudo prefix later privileged calls carry."""
        return _PREFIX

    @property
    def failure_reason(self) -> str | None:
        """Return the last recorded failure reason, kept independently of ``_failure``."""
        with self._lock:
            return self._failure_reason

    def start(
        self,
        *,
        report: stream.Report | None = None,
        stage: str = "preflight",
    ) -> SudoSession:
        """Obtain a ticket once and start this session's single refresher thread.

        The session lock covers the prompt and the thread creation. After a
        successful start, a second concurrent or later caller returns this same
        session without prompting again. A failed start is cached under the lock
        too, so concurrent or later calls raise the same ``SudoAuthError``
        without running the prompt a second time.
        """
        with self._lock:
            if self._thread is not None:
                return self
            if self._start_failure is not None:
                raise SudoAuthError(self._start_failure)
            self._report = report
            self._stage = stage
            completed = stream.run(
                ("sudo", "-v") if self._interactive else ("sudo", "-n", "-v"),
                display=(
                    stream.Display.LIVE if self._interactive else stream.Display.HIDDEN
                ),
                reason=None if self._interactive else stream.HiddenReason.BACKGROUND,
                label="sudo",
                stdio=(
                    stream.Stdio.INHERIT if self._interactive else stream.Stdio.PIPE
                ),
                check=False,
                report=report,
                stage=stage,
            )
            if not completed.ok:
                self._failure = completed
                self._failure_reason = _failure_message(completed)
                self._start_failure = self._failure_reason
                raise SudoAuthError(self._failure_reason)
            self._failure = None
            self._failure_reason = None
            self._start_failure = None
            self._thread = threading.Thread(
                target=self._refresh_loop, name="sudo-session", daemon=True
            )
            self._thread.start()
            return self

    def verify(self, *, stage: str | None = None) -> None:
        """Confirm the ticket is still valid, raising SudoAuthError when it expired."""
        with self._lock:
            if stage is not None:
                self._stage = stage
            completed = self._check_ticket(report=self._report, stage=self._stage)
            if not completed.ok:
                self._failure = completed
                self._failure_reason = _failure_message(completed)
                raise SudoAuthError(self._failure_reason)
            self._failure = None
            self._failure_reason = None

    def stop(self) -> None:
        """Wake the refresher, join it with a bound, and forget the thread."""
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        self._thread = None

    def _refresh_loop(self) -> None:
        """Renew the ticket on the interval until stopped or the renewal fails."""
        while not self._stop.wait(self._interval):
            with self._lock:
                completed = self._check_ticket(report=self._report, stage=self._stage)
                if not completed.ok:
                    self._failure = completed
                    self._failure_reason = _failure_message(completed)
                    return

    def _check_ticket(
        self, *, report: stream.Report | None, stage: str
    ) -> process.Completed:
        """Run the hidden background ``sudo -n -v`` ticket check."""
        return stream.run(
            ("sudo", "-n", "-v"),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.BACKGROUND,
            label="sudo",
            check=False,
            report=report,
            stage=stage,
        )


def _failure_message(completed: process.Completed) -> str:
    """Name the failed command, its status, and the trimmed stderr."""
    detail = completed.stderr.strip()
    command = shlex.join(completed.argv)
    message = f"{command} failed with status {completed.returncode}"
    if detail:
        return f"{message}: {detail}"
    return message

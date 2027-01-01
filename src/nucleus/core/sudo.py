"""Interactive sudo authentication and a lightweight keep-alive refresher.

A single :class:`SudoSession` prompts once (``sudo -v``), then refreshes the
cached credentials in a daemon thread with ``sudo -n -v``. Strict callers never
prompt: they verify an existing ticket hidden and fail clearly when none exists.
"""

import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass

from nucleus.core import process, stream

"""Public API of the sudo session module."""
__all__ = (
    "NONINTERACTIVE_ENV",
    "SUDO_PREFIX",
    "SudoAuthError",
    "SudoSession",
    "controlling_terminal_available",
    "is_interactive",
    "noninteractive_requested",
    "with_noninteractive_env",
)

"""The strict-mode marker read from the environment."""
NONINTERACTIVE_ENV = "NUCLEUS_NONINTERACTIVE"

"""The only sudo prefix this module ever executes."""
SUDO_PREFIX: tuple[str, ...] = ("sudo", "-n")

"""The default refresh interval stays well below a five-minute timeout."""
_REFRESH_SECONDS = 55.0

"""The bounded wait when stopping the refresher thread."""
_STOP_JOIN_SECONDS = 5.0

"""The exact explanation appended to noninteractive authentication failures."""
_NONINTERACTIVE_REASON = "noninteractive mode requires a cached sudo ticket"


class SudoAuthError(RuntimeError):
    """Sudo authentication or verification failed."""


@dataclass(frozen=True)
class _Failure:
    """One failed sudo invocation, retaining its status and captured detail."""

    argv: tuple[str, ...]
    returncode: int
    stderr: str

    def message(self, *, interactive: bool) -> str:
        """Render the exact error message, explaining strict failures."""
        base = f"{' '.join(self.argv)} failed with status {self.returncode}"
        if not interactive:
            base = f"{base} ({_NONINTERACTIVE_REASON})"
        if self.stderr:
            return f"{base}: {self.stderr}"
        return base


def noninteractive_requested() -> bool:
    """Return whether the environment requests noninteractive mode."""
    return os.environ.get(NONINTERACTIVE_ENV) == "1"


def controlling_terminal_available() -> bool:
    """Return whether this process can open and read ``/dev/tty``."""
    try:
        descriptor = os.open("/dev/tty", os.O_RDWR)
    except OSError:
        return False
    try:
        return bool(os.isatty(descriptor))
    finally:
        os.close(descriptor)


def is_interactive() -> bool:
    """Return whether prompting is allowed for this process."""
    return not noninteractive_requested() and controlling_terminal_available()


def with_noninteractive_env(base: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of ``base`` with the noninteractive marker set."""
    marked = dict(base)
    marked[NONINTERACTIVE_ENV] = "1"
    return marked


def _normalize_stderr(stderr: str) -> str:
    """Trim surrounding whitespace from captured sudo stderr."""
    return stderr.strip()


def _failure(argv: tuple[str, ...], completed: process.Completed) -> _Failure | None:
    """Return failure detail for a nonzero completion, or ``None`` on success."""
    if completed.returncode == 0:
        return None
    return _Failure(
        argv=argv,
        returncode=completed.returncode,
        stderr=_normalize_stderr(completed.stderr),
    )


class SudoSession:
    """One shared sudo session with a single prompt and lazy refresh."""

    def __init__(self, *, interval: float = _REFRESH_SECONDS) -> None:
        """Resolve interaction policy internally and prepare a stopped session."""
        self._interactive = is_interactive()
        self._interval = interval
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._started = False
        self._failure: _Failure | None = None
        self._start_failure: _Failure | None = None
        self._report: stream.Report | None = None
        self._stage = "pre-apply"

    @property
    def prefix(self) -> tuple[str, ...]:
        """Return the strict sudo prefix a caller may prepend to another command."""
        return SUDO_PREFIX

    @property
    def failure_reason(self) -> str | None:
        """Return the rendered failure detail when authentication failed."""
        failure = self._start_failure or self._failure
        if failure is None:
            return None
        return failure.message(interactive=self._interactive)

    def start(
        self,
        *,
        report: stream.Report | None = None,
        stage: str = "pre-apply",
    ) -> SudoSession:
        """Offer one prompt in interactive mode, or verify hidden in strict mode."""
        self._report = report
        self._stage = stage
        with self._lock:
            if self._started:
                return self
            if self._start_failure is not None:
                raise SudoAuthError(
                    self._start_failure.message(interactive=self._interactive)
                )
            if self._interactive:
                completed = stream.run(
                    ("sudo", "-v"),
                    display=stream.Display.LIVE,
                    reason=None,
                    label="sudo",
                    stdio=stream.Stdio.INHERIT,
                    report=report,
                    stage=stage,
                    check=False,
                )
            else:
                completed = stream.run(
                    SUDO_PREFIX + ("-v",),
                    display=stream.Display.HIDDEN,
                    reason=stream.HiddenReason.BACKGROUND,
                    label="sudo",
                    stdio=stream.Stdio.PIPE,
                    report=report,
                    stage=stage,
                    check=False,
                )
            argv = ("sudo", "-v") if self._interactive else SUDO_PREFIX + ("-v",)
            failure = _failure(argv, completed)
            if failure is not None:
                self._start_failure = failure
                raise SudoAuthError(failure.message(interactive=self._interactive))
            self._started = True
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._refresh_loop,
                args=(report, stage),
                name="sudo-session",
                daemon=True,
            )
            self._thread.start()
            return self

    def verify(
        self,
        *,
        report: stream.Report | None = None,
        stage: str | None = None,
    ) -> None:
        """Verify the cached ticket under the session lock without prompting."""
        if report is None:
            report = self._report
        if stage is None:
            stage = self._stage
        self._stage = stage
        with self._lock:
            argv = SUDO_PREFIX + ("-v",)
            completed = stream.run(
                argv,
                display=stream.Display.HIDDEN,
                reason=stream.HiddenReason.BACKGROUND,
                label="sudo",
                stdio=stream.Stdio.PIPE,
                report=report,
                stage=stage,
                check=False,
            )
            failure = _failure(argv, completed)
            self._failure = failure
            if failure is not None:
                raise SudoAuthError(failure.message(interactive=self._interactive))

    def _refresh_loop(self, report: stream.Report | None, stage: str) -> None:
        """Wait between hidden refreshes until instructed to stop."""
        while not self._stop.wait(self._interval):
            with self._lock:
                if self._stop.is_set():
                    return
                stage = self._stage
                argv = SUDO_PREFIX + ("-v",)
                completed = stream.run(
                    argv,
                    display=stream.Display.HIDDEN,
                    reason=stream.HiddenReason.BACKGROUND,
                    label="sudo",
                    stdio=stream.Stdio.PIPE,
                    report=report,
                    stage=stage,
                    check=False,
                )
                self._failure = _failure(argv, completed)

    def stop(self) -> None:
        """Stop the refresher and join it without touching sudo."""
        self._stop.set()
        thread = self._thread
        self._thread = None
        self._started = False
        self._start_failure = None
        self._failure = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=_STOP_JOIN_SECONDS)

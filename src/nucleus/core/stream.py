"""The single observed-child runner, with live visibility, capture, and lock watches.

``nucleus.core.stream.run`` is the one engine for every child process: it
forwards child output immediately and unbuffered, prefixes every forwarded
line with the caller's label unless that label is empty, writes complete lines
atomically, and still returns the raw captured streams as
:class:`nucleus.core.process.Completed`.
``Display.LIVE`` forwards child output immediately and unbuffered while
``Display.HIDDEN`` stays silent and requires a :class:`HiddenReason`. A stage a
report hides runs silent, so ``progress_seconds`` draws the child's newest line
as one transient line and reports a heartbeat on its interval; without the
heartbeat a stage that runs for minutes looks hung. A
:class:`Report` gates console visibility by stage and owns the run log, which
never keeps text from a ``SECRET`` or ``PROTOCOL`` child and still archives a
``BACKGROUND`` one. A :class:`LockWatch` starts only when the configured
marker line appears, reports its elapsed time, and expires the whole child tree
when the watched wait exceeds its deadline; prompts stay unbuffered, and expiry
stops pump forwarding before terminating the child so termination output is
never forwarded before or after the expiry callback.

The module also owns writing captured child output to this process's console,
which cannot always carry it: :func:`forward_text` picks the one replacement
policy every forwarder here uses.
"""

import codecs
import io
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, NoReturn, Protocol, TextIO, cast

from nucleus.core import logs_settings, output, process
from nucleus.core.identity import Identity

"""Public API of this module."""
__all__ = (
    "Display",
    "HiddenReason",
    "LockWatch",
    "Report",
    "Stdio",
    "WaitExpired",
    "forward_text",
    "run",
)

"""How long a stalled command gets between SIGTERM and SIGKILL, in seconds."""
_TERM_GRACE = 1.0

"""How long readers drain after the direct child exits, in seconds."""
_DRAIN_GRACE = 1.0

"""How long an ended child gets to be collected before the run names it as stuck."""
_REAP_GRACE = 5.0

"""How long an interrupted child gets to act on the forwarded interrupt, in seconds."""
_INTERRUPT_GRACE = 2.0

"""How often the caller thread polls the child and the watch, in seconds."""
_POLL_SECONDS = 0.02

"""How long a stopped reader gets to finish an in-flight line, in seconds."""
_STOP_GRACE = 0.5

"""The most child lines a hidden failure tail may carry."""
_TAIL_LINES = 20

"""The most UTF-8 bytes a hidden failure tail may carry."""
_TAIL_BYTES = 4096

"""The one process-wide lock that keeps forwarded lines atomic."""
_LOCK = threading.Lock()


class Display(StrEnum):
    """Whether a child's output forwards immediately and unbuffered or stays hidden."""

    LIVE = "live"
    HIDDEN = "hidden"


class HiddenReason(StrEnum):
    """Why a child is hidden; every hidden invocation names one.

    ``SECRET`` and ``PROTOCOL`` text is key material or a machine-read answer, so
    it never reaches the run log either; ``BACKGROUND`` text is archived there.
    """

    SECRET = "secret"
    PROTOCOL = "protocol"
    BACKGROUND = "background"


class Stdio(StrEnum):
    """How the child's standard streams attach to this process."""

    PIPE = "pipe"
    INHERIT = "inherit"
    DEVNULL = "devnull"


@dataclass(frozen=True, slots=True)
class WaitExpired:
    """A lock-marker wait that outlived its deadline."""

    argv: tuple[str, ...]
    waited: int
    deadline: int
    last_output_age: float


@dataclass(frozen=True, slots=True)
class LockWatch:
    """A marker-driven lock wait with progress and expiry callbacks."""

    start_marker: str
    end_marker: str | None
    deadline: int
    interval: int
    on_wait: Callable[[int], None]
    on_expire: Callable[[WaitExpired], NoReturn]
    on_end: Callable[[int], None] | None = None


@dataclass(frozen=True, slots=True)
class Report:
    """The visibility policy and log destination of one reported command run."""

    verbose_stages: frozenset[str]
    log_path: Path | None
    """Where a hidden ``BACKGROUND`` child's lines are appended, or ``None``."""
    stream_failure_tail: bool = True
    """Whether ``stream.run`` prints its own hidden-failure summary and tail.

    Apply's CLI sets this false because it owns the one final F1 summary and keeps
    its derived tail console-only; standalone callers keep the default true.
    """
    failure_hint: str | None = None
    """A guidance line printed after the bounded hidden-failure tail when set."""

    def shows(self, stage: str) -> bool:
        """Return whether ``stage`` streams child output live."""
        return stage in self.verbose_stages

    @classmethod
    def for_command(
        cls,
        stages: Sequence[str],
        selected: Sequence[str] | str,
        log_path: Path | None,
        *,
        stream_failure_tail: bool = True,
        failure_hint: str | None = None,
    ) -> Report:
        """Build the report for ``stages`` after validating the selected tokens.

        ``selected`` is either one comma-separated string or a sequence of stage
        tokens.

        Raises:
            ValueError: When a known stage or a selected token is empty or a
                selected token is not a known stage.
        """
        known = frozenset(_stage_tokens(stages))
        tokens = selected.split(",") if isinstance(selected, str) else tuple(selected)
        for token in tokens:
            if not token.strip():
                raise ValueError("empty stage token")
            if token not in known:
                raise ValueError(f"unknown stage: {token!r}")
        return cls(frozenset(tokens), log_path, stream_failure_tail, failure_hint)


class _LogSink(Protocol):
    """One log file the run writes child lines through and closes."""

    def write(self, text: str, /) -> int | None:
        """Append ``text`` to the log."""

    def flush(self) -> None:
        """Flush what has been appended."""

    def close(self) -> None:
        """Close the log."""


def run(
    argv: Sequence[str],
    *,
    display: Display,
    label: str,
    reason: HiddenReason | None = None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    unset_env: Sequence[str] = (),
    input: str | None = None,
    timeout: float | None = None,
    watch: LockWatch | None = None,
    check: bool = False,
    stdio: Stdio = Stdio.PIPE,
    log: Path | None = None,
    merge: bool = False,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stage: str = "",
    identity: Identity | None = None,
    report: Report | None = None,
    progress_seconds: float | None = None,
) -> process.Completed:
    """Run one child, forwarding LIVE child output immediately and unbuffered.

    An empty ``label`` forwards each child line unmodified, for a child that
    writes its own label. ``progress_seconds`` draws a hidden stage's newest
    line as one transient console row and reports a heartbeat on that interval;
    ``identity`` names that row and defaults to the stage id as its own name.
    """
    if not argv:
        raise ValueError("argv must not be empty")
    command = tuple(argv)
    if display is Display.HIDDEN and reason is None:
        raise ValueError("hidden display needs a hidden reason")
    if display is Display.HIDDEN and log is not None:
        raise ValueError("hidden display cannot write a log")
    if merge and stdio is not Stdio.PIPE:
        raise ValueError("merge needs the pipe stdio")
    if input is not None and stdio is not Stdio.PIPE:
        raise ValueError("input needs the pipe stdio")
    if watch is not None:
        if watch.deadline < 0:
            raise ValueError("lock watch deadline must not be negative")
        if watch.interval <= 0:
            raise ValueError("lock watch interval must be positive")
    if progress_seconds is not None:
        if progress_seconds <= 0:
            raise ValueError("progress interval must be positive")
        if not stage:
            raise ValueError("progress needs a stage label")

    encoded_input = None if input is None else input.encode("utf-8")
    out_sink = out if out is not None else sys.stdout
    err_sink = err if err is not None else sys.stderr
    paint = output.palette_for(out_sink, err_sink)
    out_paint = _destination_palette(paint, stderr=False)
    err_paint = _destination_palette(paint, stderr=True)
    live = display is Display.LIVE
    stage_visible = report is None or report.shows(stage)
    shown = live and stage_visible
    hidden_stage = live and report is not None and not stage_visible
    secret = display is Display.HIDDEN and reason is HiddenReason.SECRET
    protocol = display is Display.HIDDEN and reason is HiddenReason.PROTOCOL
    # WHY: a probe's answer is not a report.
    report_log_path = (
        report.log_path
        if report is not None
        and report.log_path is not None
        and not shown
        and not secret
        and not protocol
        else None
    )
    progress = (
        _Progress(
            identity=identity if identity is not None else Identity(stage, stage),
            interval=progress_seconds,
        )
        if progress_seconds is not None and hidden_stage
        else None
    )

    child_env = dict(os.environ)
    if env is not None:
        child_env.update(env)
    for name in unset_env:
        child_env.pop(name, None)
    if live and stdio is Stdio.PIPE:
        child_env.setdefault("PYTHONUNBUFFERED", "1")

    stdin_arg: int | None
    stdout_arg: int | None
    stderr_arg: int | None
    if stdio is Stdio.INHERIT:
        stdin_arg = None
        stdout_arg = None
        stderr_arg = None
    elif stdio is Stdio.DEVNULL:
        stdin_arg = subprocess.DEVNULL
        stdout_arg = subprocess.DEVNULL
        stderr_arg = subprocess.DEVNULL
    elif merge:
        stdin_arg = subprocess.PIPE if encoded_input is not None else None
        stdout_arg = subprocess.PIPE
        stderr_arg = subprocess.STDOUT
    else:
        stdin_arg = subprocess.PIPE if encoded_input is not None else None
        stdout_arg = subprocess.PIPE
        stderr_arg = subprocess.PIPE

    log_handle: _LogSink | None = None
    report_handle: _LogSink | None = None
    same_log_path = (
        live
        and log is not None
        and report is not None
        and report.log_path is not None
        and log.resolve() == report.log_path.resolve()
    )
    try:
        if log is not None and live:
            log_handle = _open_log(log)
        if (
            report is not None
            and report.log_path is not None
            and not secret
            and not protocol
            and not same_log_path
        ):
            report_handle = _open_log(report.log_path)
    except BaseException:
        _close(log_handle)
        raise

    # WHY only a child the run may have to end leads its own group: a child in
    # its own group leaves the terminal's foreground group, and the terminal
    # then stops it on the first read (SIGTTIN) or the first change (SIGTTOU) of
    # that terminal, which a job that repairs or drives the terminal does.
    # Handing the foreground over instead would take the interrupt away from
    # this process, which is what turns the operator's Ctrl-C into its own
    # status and one failure line. WHY not ``start_new_session``: a new session
    # drops the controlling terminal, and the children that inherit this one
    # (``sudo -v``, the apply launcher) prompt on it. WHY the scope stays the
    # children a run may end: that is the deliberate inverse of "give every
    # supervised child ``start_new_session``", kept so the prompting children
    # above keep that terminal.
    grouped = timeout is not None or (watch is not None and watch.deadline > 0)
    child: subprocess.Popen[bytes]
    try:
        if sys.platform != "win32" and grouped:
            child = subprocess.Popen(
                command,
                cwd=cwd,
                env=child_env,
                stdin=stdin_arg,
                stdout=stdout_arg,
                stderr=stderr_arg,
                process_group=0,
            )
        else:
            child = subprocess.Popen(
                command,
                cwd=cwd,
                env=child_env,
                stdin=stdin_arg,
                stdout=stdout_arg,
                stderr=stderr_arg,
            )
    except BaseException:
        _close(report_handle)
        _close(log_handle)
        raise

    tail = _Tail() if hidden_stage and report.stream_failure_tail else None
    # WHY no arm ending the child here: ``_supervise`` ends it on every
    # exception it can raise, and a second arm would repeat the signal and the
    # bounded reaps (about eight seconds) on a child the first one left behind,
    # printing the survivor line twice on a run that is already failing.
    try:
        return _supervise(
            child,
            command=command,
            label=label,
            show_console=shown,
            out_sink=out_sink,
            err_sink=err_sink,
            log_handle=log_handle,
            report_handle=report_handle if report_log_path is not None else None,
            report_log_path=report_log_path,
            tail=tail,
            failure_hint=report.failure_hint if report is not None else None,
            out_paint=out_paint,
            err_paint=err_paint,
            progress=progress,
            encoded_input=encoded_input,
            timeout=timeout,
            watch=watch,
            stdio=stdio,
            check=check,
        )
    finally:
        _close(report_handle)
        _close(log_handle)


def forward_text(stream: TextIO, text: str) -> None:
    """Write captured child output to ``stream``, replacing what it cannot encode.

    The replacement rule is ``nucleus.core.output.write_text``, which the
    transient progress line shares.
    """
    output.write_text(stream, text)


def _supervise(
    child: subprocess.Popen[bytes],
    *,
    command: tuple[str, ...],
    label: str,
    show_console: bool,
    out_sink: TextIO,
    err_sink: TextIO,
    log_handle: _LogSink | None,
    report_handle: _LogSink | None,
    report_log_path: Path | None,
    tail: _Tail | None,
    failure_hint: str | None,
    out_paint: output.Palette,
    err_paint: output.Palette,
    progress: _Progress | None,
    encoded_input: bytes | None,
    timeout: float | None,
    watch: LockWatch | None,
    stdio: Stdio,
    check: bool,
) -> process.Completed:
    """Pump the child's pipes, apply timeout and watch, and return its captured result."""
    activity = _Activity()
    watcher = _Watcher(watch) if watch is not None else None
    writer: threading.Thread | None = None

    stdout_raw: list[str] = []
    stderr_raw: list[str] = []
    pumps: list[tuple[_Pump, threading.Thread, io.BufferedReader]] = []
    started_at = time.monotonic()
    waiting_since: float | None = None
    next_report = 0.0

    def clear_progress() -> None:
        """Erase the transient line and forget it, before any other line is written."""
        if progress is None or not progress.shown:
            return
        output.clear_transient(err_sink)
        progress.shown = False

    def show_progress(now: float) -> None:
        """Draw the newest child line and report the heartbeat on its interval."""
        if progress is None:
            return
        text = activity.text()
        if text is not None and text != "" and text != progress.last_text:
            output.transient(
                err_sink,
                progress.identity,
                text,
                elapsed=now - progress.started_at,
                age=activity.age(),
                frame=int(now * 8),
                paint=err_paint,
                columns=output.terminal_columns(err_sink),
                glyphs=output.glyphs_for(err_sink),
            )
            progress.last_text = text
            progress.shown = True
        if now < progress.next_heartbeat:
            return
        clear_progress()
        last = (
            f"last output {output.duration(activity.age())} ago"
            if activity.seen()
            else "no output yet"
        )
        _write_line(
            err_sink,
            None,
            None,
            progress.identity.name,
            f"still running, {output.duration(now - progress.started_at)}, {last}",
            err_paint,
            None,
        )
        # WHY from the current read: catching up from the missed deadline emits
        # one line per poll after a suspended host resumes.
        progress.next_heartbeat = now + progress.interval

    def drain() -> None:
        """Run the watch callbacks queued since the last drain."""
        nonlocal waiting_since, next_report
        if watcher is None or watch is None:
            return
        for kind, at in watcher.drain():
            if kind == "start":
                waiting_since = at
                next_report = at + watch.interval
                clear_progress()
                watch.on_wait(0)
            elif kind == "end" and waiting_since is not None:
                elapsed = int(at - waiting_since)
                waiting_since = None
                if watch.on_end is not None:
                    clear_progress()
                    watch.on_end(elapsed)

    expired_wait: float | None = None
    timed_out = False
    pumps_finished = False
    try:
        # WHY the writer starts here: its thread can refuse to start, and the
        # arm below is what ends a child whose supervisor never got going.
        if encoded_input is not None and child.stdin is not None:
            writer = threading.Thread(
                target=_write_input, args=(child.stdin, encoded_input), daemon=True
            )
            writer.start()
        if stdio is Stdio.PIPE:
            for pipe, sink, raw, paint in (
                (
                    child.stdout,
                    out_sink if show_console else None,
                    stdout_raw,
                    out_paint,
                ),
                (
                    child.stderr,
                    err_sink if show_console else None,
                    stderr_raw,
                    err_paint,
                ),
            ):
                if pipe is None:
                    continue
                reader = cast(io.BufferedReader, pipe)
                pump = _Pump(
                    reader,
                    sink=sink,
                    log_handle=log_handle,
                    report_handle=report_handle,
                    label=label,
                    watcher=watcher,
                    activity=activity,
                    raw=raw,
                    paint=paint,
                    tail=tail,
                )
                thread = threading.Thread(target=pump.run, daemon=True)
                thread.start()
                pumps.append((pump, thread, reader))

        while True:
            drain()
            if child.poll() is not None:
                break
            now = time.monotonic()
            if (
                watch is not None
                and waiting_since is not None
                and watch.deadline > 0
                and now - waiting_since >= watch.deadline
            ):
                expired_wait = now - waiting_since
                break
            if watch is not None and waiting_since is not None:
                while now >= next_report:
                    clear_progress()
                    watch.on_wait(int(now - waiting_since))
                    next_report += watch.interval
            show_progress(now)
            if timeout is not None and now - started_at >= timeout:
                timed_out = True
                break
            time.sleep(_POLL_SECONDS)

        if expired_wait is not None and watch is not None:
            # WHY stop before terminating: output a signal handler emits while
            # shutting down is not live progress, and draining it could emit an
            # end marker or line after the watch had already expired.
            clear_progress()
            for pump, _pump_thread, _reader in pumps:
                pump.stop()
            process.end_tree(child, label=label, grace=_TERM_GRACE)
            _reap(child, label=label, err_sink=err_sink, paint=err_paint)
            _finish_pumps(pumps)
            pumps_finished = True
            clear_progress()
            watch.on_expire(
                WaitExpired(
                    argv=command,
                    waited=int(expired_wait),
                    deadline=watch.deadline,
                    last_output_age=activity.age(),
                )
            )
            raise RuntimeError("lock watch expiry callback returned")
        if timed_out:
            clear_progress()
            process.end_tree(child, label=label, grace=_TERM_GRACE)
            _reap(child, label=label, err_sink=err_sink, paint=err_paint)
            _finish_pumps(pumps)
            pumps_finished = True
            raise TimeoutError(f"timed out after {timeout}s: {command!r}")

        returncode = child.wait()
        _finish_pumps(pumps)
        pumps_finished = True
        drain()
        completed = process.Completed(
            argv=command,
            returncode=returncode,
            stdout="".join(stdout_raw),
            stderr="".join(stderr_raw),
        )
        if tail is not None and not completed.ok:
            clear_progress()
            _emit_failure_tail(
                label=label,
                command=command,
                status=returncode,
                tail=tail.text(),
                log_path=report_log_path,
                failure_hint=failure_hint,
                paint=err_paint,
                out_sink=out_sink,
                err_sink=err_sink,
            )
        if check and not completed.ok:
            raise process.CommandFailed(completed)
        return completed
    except BaseException as error:
        clear_progress()
        if child.poll() is None:
            # WHY the pumps keep running: the child's shutdown output and the
            # failure tail a hidden stage reports are part of this run's record,
            # and a pump stopped before the signal drops both from the console
            # and the run log.
            _end_child(
                child, error=error, label=label, err_sink=err_sink, paint=err_paint
            )
        raise
    finally:
        if not pumps_finished:
            _finish_pumps(pumps)
        clear_progress()


class _Activity:
    """The most recent child output: when it arrived and its newest line."""

    def __init__(self) -> None:
        """Record the start time until the first output arrives."""
        self._lock = threading.Lock()
        self._at = time.monotonic()
        self._text: str | None = None
        self._seen = False

    def touch(self) -> None:
        """Record the current time as the latest child output."""
        with self._lock:
            self._at = time.monotonic()
            self._seen = True

    def note(self, line: str) -> None:
        """Record ``line`` as the newest child output at the current time."""
        with self._lock:
            self._at = time.monotonic()
            self._text = line
            self._seen = True

    def age(self) -> float:
        """Return how many seconds have passed since the latest child output."""
        with self._lock:
            return time.monotonic() - self._at

    def text(self) -> str | None:
        """Return the newest child line, or ``None`` before the child writes one."""
        with self._lock:
            return self._text

    def seen(self) -> bool:
        """Return whether the child produced any output, complete line or not."""
        with self._lock:
            return self._seen


class _Progress:
    """The transient row and heartbeat state of one hidden stage."""

    def __init__(self, *, identity: Identity, interval: float) -> None:
        """Start the heartbeat one ``interval`` from now with no row shown."""
        self.identity = identity
        self.interval = interval
        self.started_at = time.monotonic()
        self.next_heartbeat = self.started_at + interval
        self.last_text: str | None = None
        self.shown = False


class _Watcher:
    """The marker state machine shared by the reader threads."""

    def __init__(self, watch: LockWatch) -> None:
        """Start before the marker with an empty event queue."""
        self._watch = watch
        self._lock = threading.Lock()
        self._state = "before"
        self._events: deque[tuple[str, float]] = deque()

    def observe(self, line: str) -> None:
        """Advance the marker state and queue start and end events in order."""
        with self._lock:
            if self._state == "before":
                if self._watch.start_marker in line:
                    self._state = "waiting"
                    self._events.append(("start", time.monotonic()))
            elif self._state == "waiting":
                end_marker = self._watch.end_marker
                if end_marker is not None:
                    if end_marker in line:
                        self._state = "ended"
                        self._events.append(("end", time.monotonic()))
                elif self._watch.start_marker not in line:
                    self._state = "ended"
                    self._events.append(("end", time.monotonic()))

    def drain(self) -> list[tuple[str, float]]:
        """Return and clear the queued events for the caller thread."""
        with self._lock:
            events = list(self._events)
            self._events.clear()
        return events


class _Tail:
    """The bounded tail of the last child lines a hidden failure may show."""

    def __init__(self) -> None:
        """Start with no recorded child lines."""
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=_TAIL_LINES)

    def add(self, line: str) -> None:
        """Record one child line, dropping the oldest beyond the line bound."""
        with self._lock:
            self._lines.append(line)

    def text(self) -> str:
        """Return the recorded lines joined and bounded to the byte limit."""
        with self._lock:
            lines = list(self._lines)
        encoded = "\n".join(lines).encode("utf-8")
        if len(encoded) <= _TAIL_BYTES:
            return "\n".join(lines)
        return encoded[-_TAIL_BYTES:].decode("utf-8", errors="ignore")


class _Pump:
    """Decode one child pipe, capture its raw text, and forward its complete lines."""

    def __init__(
        self,
        pipe: io.BufferedReader,
        *,
        sink: TextIO | None,
        log_handle: _LogSink | None,
        report_handle: _LogSink | None,
        label: str,
        watcher: _Watcher | None,
        activity: _Activity,
        raw: list[str],
        paint: output.Palette,
        tail: _Tail | None,
    ) -> None:
        """Bind the reader to its sinks, logs, label, and shared buffers."""
        self._pipe = pipe
        self._sink = sink
        self._log_handle = log_handle
        self._report_handle = report_handle
        self._label = label
        self._watcher = watcher
        self._activity = activity
        self._raw = raw
        self._paint = paint
        self._tail = tail
        self._stopped = threading.Event()
        self._pending_cr = False
        self._close_lock = threading.Lock()
        self._close_started = False

    def stop(self) -> None:
        """Prevent any later line from reaching a sink or log."""
        self._stopped.set()

    def close_reader(self) -> None:
        """Start closing the raw read end at most once on a daemon thread."""
        # WHY a daemon thread: on Windows closing a pipe handle with a blocked
        # reader waits for the pending read, while on Linux the close does not
        # wake the blocked reader, so the close must neither block the caller
        # nor run twice when a survivor is finished on more than one path.
        with self._close_lock:
            if self._close_started:
                return
            self._close_started = True
        threading.Thread(target=self._close_raw, daemon=True).start()

    def _close_raw(self) -> None:
        """Close the raw read end, tolerating a pipe already gone."""
        try:
            # WHY the raw end: closing the buffered wrapper waits on the reader's
            # internal lock while it is blocked in read1, so close the raw fd
            # instead and let the daemon reader observe the closed end.
            self._pipe.raw.close()
        except OSError:
            # WHY: the pipe may already be gone on another path; the daemon
            # reader is done either way.
            pass

    def run(self) -> None:
        """Read until EOF, forwarding complete lines and capturing raw text."""
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        partial = ""
        try:
            while True:
                chunk = self._pipe.read1(4096)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                if text:
                    self._raw.append(text)
                    self._activity.touch()
                    partial = self._feed(partial + text)
            tail = decoder.decode(b"", final=True)
            if tail:
                self._raw.append(tail)
                self._activity.touch()
                partial = self._feed(partial + tail)
        except OSError, ValueError:
            # WHY: the caller closes the read end after the drain grace when a
            # grandchild still holds the pipe; the reader is done then.
            return
        if partial:
            self._emit(partial)

    def _feed(self, buffer: str) -> str:
        """Emit each complete line in ``buffer`` and return its unterminated tail."""
        lines, remainder, pending = _split_lines(buffer, self._pending_cr)
        self._pending_cr = pending
        for line in lines:
            self._emit(line)
        return remainder

    def _emit(self, line: str) -> None:
        """Apply marker matching to ``line`` and forward it to every active sink."""
        if self._stopped.is_set():
            return
        if self._watcher is not None:
            self._watcher.observe(line)
        if self._tail is not None:
            self._tail.add(line)
        self._activity.note(line)
        if (
            self._sink is None
            and self._log_handle is None
            and self._report_handle is None
        ):
            return
        _write_line(
            self._sink,
            self._log_handle,
            self._report_handle,
            self._label,
            line,
            self._paint,
            self._stopped,
        )


def _stage_tokens(stages: Sequence[str]) -> tuple[str, ...]:
    """Return the known stage tokens after refusing empty or blank ones.

    Raises:
        ValueError: When a stage token is empty or whitespace only.
    """
    tokens = tuple(stages)
    for token in tokens:
        if not token.strip():
            raise ValueError("empty stage token")
    return tokens


def _split_lines(buffer: str, pending_cr: bool = False) -> tuple[list[str], str, bool]:
    """Split complete newline- or carriage-return-terminated lines from ``buffer``.

    ``pending_cr`` names whether the previous read ended on a carriage return,
    so a leading line feed here closes that CRLF instead of opening a blank
    line. The returned flag carries the same state to the next read.
    """
    lines: list[str] = []
    start = 0
    index = 0
    length = len(buffer)
    if pending_cr and index < length and buffer[index] == "\n":
        index = 1
        start = 1
    while index < length:
        char = buffer[index]
        if char == "\n" or char == "\r":
            lines.append(buffer[start:index])
            index += 1
            if char == "\r" and index < length and buffer[index] == "\n":
                index += 1
            start = index
        else:
            index += 1
    trailing = pending_cr if not buffer else buffer.endswith("\r")
    return lines, buffer[start:], trailing


def _write_line(
    sink: TextIO | None,
    log_handle: _LogSink | None,
    report_handle: _LogSink | None,
    label: str,
    line: str,
    paint: output.Palette,
    stopped: threading.Event | None,
) -> None:
    """Write one child line to every active sink atomically, prefixed only when labelled."""
    if label:
        plain = f"{label}: {line}\n" if line else f"{label}:\n"
        console = (
            f"{output.format_stream_line(label, line, paint)}\n"
            if sink is not None
            else None
        )
    else:
        plain = f"{line}\n"
        console = f"{line}\n" if sink is not None else None
    with _LOCK:
        if stopped is not None and stopped.is_set():
            return
        if sink is not None and console is not None:
            forward_text(sink, console)
        if log_handle is not None:
            log_handle.write(plain)
            log_handle.flush()
        if report_handle is not None:
            report_handle.write(plain)
            report_handle.flush()


def _destination_palette(paint: output.Palette, *, stderr: bool) -> output.Palette:
    """Return the palette a write to one destination uses for every style."""
    enabled = paint.stderr_enabled if stderr else paint.stdout_enabled
    return output.Palette(stdout_enabled=enabled, stderr_enabled=enabled)


def _emit_failure_tail(
    *,
    label: str,
    command: tuple[str, ...],
    status: int,
    tail: str,
    log_path: Path | None,
    failure_hint: str | None,
    paint: output.Palette,
    out_sink: TextIO,
    err_sink: TextIO,
) -> None:
    """Report one hidden child's failure with its bounded tail and optional hint."""
    summary = f"hidden child failed with status {status}: {shlex.join(command)}"
    if log_path is not None:
        summary = f"{summary}, log: {log_path}"
    lines: list[str] = []
    if tail:
        if label:
            lines.extend(
                f"{label}: {line}" if line else f"{label}:" for line in tail.split("\n")
            )
        else:
            lines.extend(tail.split("\n"))
    if failure_hint is not None:
        lines.append(f"{label}: {failure_hint}" if label else failure_hint)
    message = summary if not lines else f"{summary}\n" + "\n".join(lines)
    output.emit(
        label,
        message,
        level=output.Level.ERROR,
        palette=paint,
        stdout=out_sink,
        stderr=err_sink,
    )


def _open_log(path: Path) -> _LogSink:
    """Create ``path``'s parent directories and open it for appending.

    A path an active run log holds is opened through that log instead, so the
    console tee and a hidden stage spend one budget in one order rather than
    appending to one file through two handles.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    shared = logs_settings.join(path)
    if shared is not None:
        return shared
    # WHY no newline translation: the shared capped log this falls back from
    # opens with ``newline=""``, so a fallback that translated newlines would
    # write a different file than the shared path on a platform whose separator
    # is not one LF.
    return path.open("a", encoding="utf-8", newline="")


def _close(handle: _LogSink | None) -> None:
    """Close ``handle`` when one is open."""
    if handle is not None:
        handle.close()


def _write_input(pipe: IO[bytes], payload: bytes) -> None:
    """Write ``payload`` on the child's stdin and close it."""
    try:
        pipe.write(payload)
    except BrokenPipeError:
        # WHY: a child can exit before reading all its input; the pipe is closed
        # below and the child's own output decides the outcome.
        pass
    finally:
        try:
            pipe.close()
        except BrokenPipeError:
            # WHY: closing a pipe whose reader already exited flushes nothing.
            pass


def _finish_pumps(
    pumps: Sequence[tuple[_Pump, threading.Thread, io.BufferedReader]],
) -> None:
    """Join readers within the drain grace, stop survivors, and close their read ends."""
    deadline = time.monotonic() + _DRAIN_GRACE
    for _pump, thread, _reader in pumps:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(timeout=remaining)
    survivors = [entry for entry in pumps if entry[1].is_alive()]
    for pump, _thread, _reader in survivors:
        pump.stop()
    for pump, _thread, _reader in survivors:
        pump.close_reader()
    stop_deadline = time.monotonic() + _STOP_GRACE
    for _pump, thread, _reader in survivors:
        remaining = stop_deadline - time.monotonic()
        if remaining > 0:
            thread.join(timeout=remaining)


def _end_child(
    child: subprocess.Popen[bytes],
    *,
    error: BaseException,
    label: str,
    err_sink: TextIO,
    paint: output.Palette,
) -> None:
    """End the child's tree after ``error``, forwarding an interrupt before the signals.

    WHY the forward only to a grouped child: a child that leads its own group no
    longer receives the terminal's interrupt, so forwarding it lets the child's
    own handler print its one failure line and report the SIGINT status instead
    of the SIGTERM status a bare tree end would report; an ungrouped child shares
    this process's group, so a terminal interrupt has already signalled it and a
    second interrupt would reach a nested run that is still unwinding, while an
    interrupt sent to this pid alone (``kill -INT``) never reaches that child at
    all, so the tree end below is the only signal it receives. WHY not on
    Windows: there is no SIGINT to forward there, ``os.kill`` terminates the
    direct child alone, and the tree is ended by ``taskkill /T`` below. WHY the
    bound: a child that ignores a signal must not hang the run that is already
    failing.
    """
    # WHY ``child.stdin`` is never closed here: ``_write_input`` owns that pipe
    # on its own daemon thread, so closing it under the writer raises there and
    # prints a second traceback from a thread nobody is watching.
    if isinstance(error, KeyboardInterrupt) and sys.platform != "win32":
        if process.leads_group(child):
            process.signal_tree(child, signal.SIGINT, label=label)
            if _collected(child, _INTERRUPT_GRACE):
                return
    process.end_tree(child, label=label, grace=_TERM_GRACE)
    _reap(child, label=label, err_sink=err_sink, paint=paint)


def _collected(child: subprocess.Popen[bytes], timeout: float) -> bool:
    """Return whether ``child`` exited within ``timeout`` seconds."""
    try:
        child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return True


def _reap(
    child: subprocess.Popen[bytes],
    *,
    label: str,
    err_sink: TextIO,
    paint: output.Palette,
) -> None:
    """Collect an ended child within the reap grace and name one that outlives it.

    WHY the bound: the child may be stuck in the kernel with SIGKILL already
    delivered, and waiting for it would hang the path that carries the error the
    caller is about to re-raise. WHY the report: a process left behind is a fact
    the operator has to learn, and silence here is what hid the negative-pid bug.
    """
    deadline = time.monotonic() + _REAP_GRACE
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            child.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            break
        except KeyboardInterrupt:
            # WHY: a second operator interrupt while cleaning up must not leave
            # the child uncollected or suppress the survivor report; the grace
            # deadline still bounds the wait.
            continue
        return
    survivor = f"process {child.pid} survived SIGKILL and was left behind"
    _write_line(err_sink, None, None, label, survivor, paint, None)

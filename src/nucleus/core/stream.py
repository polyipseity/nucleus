"""The single observed-child runner, with live visibility, capture, and lock watches.

``nucleus.core.stream.run`` is the one engine for every child process: it
announces the command and its input before spawn, prefixes every forwarded
message line with the caller's label, writes complete lines atomically, and
still returns the raw captured streams as :class:`nucleus.core.process.Completed`.
``Display.LIVE`` shows the child while ``Display.HIDDEN`` stays silent and
requires a :class:`HiddenReason`. A :class:`LockWatch` starts only when the
configured marker line appears, reports its elapsed time, and expires the whole
child tree when the watched wait exceeds its deadline.

The module also owns writing captured child output to this process's console,
which cannot always carry it: :func:`forward_text` picks the one replacement
policy every forwarder here uses.
"""

import codecs
import io
import os
import shlex
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, NoReturn, TextIO, cast

from nucleus.core import process

"""Public API of this module."""
__all__ = (
    "Display",
    "HiddenReason",
    "LockWatch",
    "Stdio",
    "WaitExpired",
    "forward_text",
    "run",
)

"""How long a stalled command gets between SIGTERM and SIGKILL, in seconds."""
_TERM_GRACE = 1.0

"""How long readers drain after the direct child exits, in seconds."""
_DRAIN_GRACE = 1.0

"""How often the caller thread polls the child and the watch, in seconds."""
_POLL_SECONDS = 0.02

"""The one process-wide lock that keeps forwarded lines and announcements atomic."""
_LOCK = threading.Lock()


class Display(StrEnum):
    """Whether a child's inputs and output are shown or hidden."""

    LIVE = "live"
    HIDDEN = "hidden"


class HiddenReason(StrEnum):
    """Why a child is hidden; every hidden invocation names one."""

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


def run(
    argv: Sequence[str],
    *,
    display: Display,
    label: str,
    reason: HiddenReason | None = None,
    shown_argv: Sequence[str] | None = None,
    shown_input: str | None = None,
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
) -> process.Completed:
    """Run one child with live visibility and optional marker-watched expiry."""
    if not argv:
        raise ValueError("argv must not be empty")
    command = tuple(argv)
    if display is Display.HIDDEN and reason is None:
        raise ValueError("hidden display needs a hidden reason")
    if merge and stdio is not Stdio.PIPE:
        raise ValueError("merge needs the pipe stdio")
    if input is not None and stdio is not Stdio.PIPE:
        raise ValueError("input needs the pipe stdio")
    if watch is not None:
        if watch.deadline < 0:
            raise ValueError("lock watch deadline must not be negative")
        if watch.interval <= 0:
            raise ValueError("lock watch interval must be positive")

    encoded_input = None if input is None else input.encode("utf-8")
    out_sink = out if out is not None else sys.stdout
    err_sink = err if err is not None else sys.stderr
    live = display is Display.LIVE

    if live:
        announcement = [
            f"{label}: running {shlex.join(shown_argv or command)}\n",
        ]
        if cwd is not None:
            announcement.append(f"{label}: cwd {cwd}\n")
        if shown_input is not None:
            announcement.append(f"{label}: stdin {shown_input!r}\n")
        elif encoded_input is not None:
            announcement.append(f"{label}: stdin {len(encoded_input)} bytes\n")
        for line in announcement:
            _announce(err_sink, line)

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

    grouped = timeout is not None or (watch is not None and watch.deadline > 0)
    child: subprocess.Popen[bytes]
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

    log_handle: TextIO | None = None
    if log is not None and live:
        log.parent.mkdir(parents=True, exist_ok=True)
        log_handle = log.open("a", encoding="utf-8")
    try:
        return _supervise(
            child,
            command=command,
            label=label,
            live=live,
            out_sink=out_sink,
            err_sink=err_sink,
            log_handle=log_handle,
            encoded_input=encoded_input,
            timeout=timeout,
            watch=watch,
            stdio=stdio,
            check=check,
        )
    finally:
        if log_handle is not None:
            log_handle.close()


def forward_text(stream: TextIO, text: str) -> None:
    """Write captured child output to ``stream``, replacing what it cannot encode.

    WHY not ``stream.write``: the capture decodes a child as UTF-8 with
    replacement, so one undecodable byte arrives as U+FFFD, and the console may
    encode as cp1252 on Windows or as ascii under ``LANG=C``. Neither that byte
    nor a check mark can be encoded back, so the write raised and ended a run
    that had already done its work. Replacement is the policy the capture already
    applies, so the console loses only the glyph.
    """
    encoding = getattr(stream, "encoding", None)
    if not isinstance(encoding, str):
        # WHY a missing encoding is not a failure: an in-memory sink records text
        # as text, so it carries nothing to narrow and nothing to lose.
        stream.write(text)
    else:
        stream.write(text.encode(encoding, errors="replace").decode(encoding))
    stream.flush()


def _supervise(
    child: subprocess.Popen[bytes],
    *,
    command: tuple[str, ...],
    label: str,
    live: bool,
    out_sink: TextIO,
    err_sink: TextIO,
    log_handle: TextIO | None,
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
    if encoded_input is not None and child.stdin is not None:
        writer = threading.Thread(
            target=_write_input, args=(child.stdin, encoded_input), daemon=True
        )
        writer.start()

    stdout_raw: list[str] = []
    stderr_raw: list[str] = []
    pumps: list[tuple[_Pump, threading.Thread, io.BufferedReader]] = []
    if stdio is Stdio.PIPE:
        for pipe, sink, raw in (
            (child.stdout, out_sink if live else None, stdout_raw),
            (child.stderr, err_sink if live else None, stderr_raw),
        ):
            if pipe is None:
                continue
            reader = cast(io.BufferedReader, pipe)
            pump = _Pump(
                reader,
                sink=sink,
                log_handle=log_handle if live else None,
                label=label,
                watcher=watcher,
                activity=activity,
                raw=raw,
            )
            thread = threading.Thread(target=pump.run, daemon=True)
            thread.start()
            pumps.append((pump, thread, reader))

    started_at = time.monotonic()
    waiting_since: float | None = None
    next_report = 0.0

    def drain() -> None:
        """Run the watch callbacks queued since the last drain."""
        nonlocal waiting_since, next_report
        if watcher is None or watch is None:
            return
        for kind, at in watcher.drain():
            if kind == "start":
                waiting_since = at
                next_report = at + watch.interval
                watch.on_wait(0)
            elif kind == "end" and waiting_since is not None:
                elapsed = int(at - waiting_since)
                waiting_since = None
                if watch.on_end is not None:
                    watch.on_end(elapsed)

    expired_wait: float | None = None
    timed_out = False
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
                watch.on_wait(int(now - waiting_since))
                next_report += watch.interval
        if timeout is not None and now - started_at >= timeout:
            timed_out = True
            break
        time.sleep(_POLL_SECONDS)

    if expired_wait is not None and watch is not None:
        process.end_tree(child, grace=_TERM_GRACE)
        child.wait()
        _finish_pumps(pumps)
        drain()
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
        process.end_tree(child, grace=_TERM_GRACE)
        child.wait()
        _finish_pumps(pumps)
        raise TimeoutError(f"timed out after {timeout}s: {command!r}")

    returncode = child.wait()
    _finish_pumps(pumps)
    drain()
    completed = process.Completed(
        argv=command,
        returncode=returncode,
        stdout="".join(stdout_raw),
        stderr="".join(stderr_raw),
    )
    if check and not completed.ok:
        raise process.CommandFailed(completed)
    return completed


class _Activity:
    """The most recent moment the child produced output."""

    def __init__(self) -> None:
        """Record the start time until the first output arrives."""
        self._lock = threading.Lock()
        self._at = time.monotonic()

    def touch(self) -> None:
        """Record the current time as the latest child output."""
        with self._lock:
            self._at = time.monotonic()

    def age(self) -> float:
        """Return how many seconds have passed since the latest child output."""
        with self._lock:
            return time.monotonic() - self._at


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


class _Pump:
    """Decode one child pipe, capture its raw text, and forward its complete lines."""

    def __init__(
        self,
        pipe: io.BufferedReader,
        *,
        sink: TextIO | None,
        log_handle: TextIO | None,
        label: str,
        watcher: _Watcher | None,
        activity: _Activity,
        raw: list[str],
    ) -> None:
        """Bind the reader to its sink, log, label, and shared buffers."""
        self._pipe = pipe
        self._sink = sink
        self._log_handle = log_handle
        self._label = label
        self._watcher = watcher
        self._activity = activity
        self._raw = raw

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
        lines, remainder = _split_lines(buffer)
        for line in lines:
            self._emit(line)
        return remainder

    def _emit(self, line: str) -> None:
        """Apply marker matching to ``line`` and forward it when display is live."""
        if self._watcher is not None:
            self._watcher.observe(line)
        if self._sink is None:
            return
        _write_line(self._sink, self._log_handle, self._label, line)


def _split_lines(buffer: str) -> tuple[list[str], str]:
    """Split complete newline- or carriage-return-terminated lines from ``buffer``."""
    lines: list[str] = []
    start = 0
    index = 0
    length = len(buffer)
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
    return lines, buffer[start:]


def _write_line(sink: TextIO, log_handle: TextIO | None, label: str, line: str) -> None:
    """Write one prefixed child line to the terminal sink and optional log atomically."""
    text = f"{label}: {line}\n" if line else f"{label}:\n"
    with _LOCK:
        forward_text(sink, text)
        if log_handle is not None:
            log_handle.write(text)
            log_handle.flush()


def _announce(sink: TextIO, text: str) -> None:
    """Write one prefixed announcement line atomically and flush it."""
    with _LOCK:
        forward_text(sink, text)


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
    """Join readers within the drain grace, closing read ends left by grandchildren."""
    deadline = time.monotonic() + _DRAIN_GRACE
    for _pump, thread, _reader in pumps:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(timeout=remaining)
    for _pump, thread, reader in pumps:
        if thread.is_alive():
            # WHY the raw end: closing the buffered wrapper waits on the reader's
            # internal lock while it is blocked in read1, so close the raw fd
            # instead and let the daemon reader observe the closed end.
            reader.raw.close()

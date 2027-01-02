"""Tests for the observed-child runner and the text forwarder."""

import ast
import importlib
import io
import os
import pathlib
import select
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn, cast, override

import pytest

from nucleus.core import (
    activation,
    dev_repos,
    logs_settings,
    output,
    process,
    repo,
    rv_packages,
    skills,
    stream,
    symlinks,
    tree,
)
from nucleus.core.identity import Identity
from nucleus.core.progress import Activity, Progress

"""Public API of this test module (empty)."""
__all__ = ()

"""The bootstrap that makes a fresh PTY the script's own controlling terminal."""
_PTY_BOOTSTRAP = (
    "import fcntl\n"
    "import os\n"
    "import termios\n"
    "os.setsid()\n"
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
)

"""The log lines the fallback-versus-shared byte agreement is pinned on."""
_LOG_LINES = ("test: ends in a newline\n", "test: does not end in a newline")

"""The child that answers the operator's interrupt the way the apply does."""
_QUIET_INTERRUPT_CHILD = (
    "import os, signal, sys, time\n"
    "signal.signal(signal.SIGINT, lambda *_args: sys.exit(130))\n"
    "print('CHILD %d' % os.getpid(), flush=True)\n"
    "time.sleep(60)\n"
)


def _run_in_pty(
    script: str, *, feed: bytes = b"", feed_at: float = 0.0, timeout: float = 20.0
) -> tuple[int, str]:
    """Run ``script`` as a session leader on a fresh PTY and return its status and text.

    WHY the session: a PTY is a terminal only for the session leader that makes
    it the controlling terminal, and these tests observe job control. WHY the
    kill: a supervised child that outlives its run holds the PTY open, so the
    deadline ends the script instead of hanging the suite.
    """
    pty = importlib.import_module("pty")
    master, slave = pty.openpty()  # ty: ignore[possibly-missing-attribute] - POSIX-only pty API
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[4] / "src")
    process = subprocess.Popen(
        (sys.executable, "-c", _PTY_BOOTSTRAP + script),
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=environment,
        close_fds=True,
    )
    os.close(slave)
    fed_at = time.monotonic() + feed_at
    text = bytearray()
    idle = 0
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            status = process.poll()
            if feed and time.monotonic() >= fed_at:
                os.write(master, feed)
                feed = b""
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    text.extend(chunk)
                    idle = 0
                    continue
                if status is not None:
                    break
            if status is not None:
                idle += 1
                if idle > 4:
                    break
    finally:
        if process.poll() is None:
            process.kill()
        status = process.wait()
        os.close(master)
    return status, text.decode("utf-8", errors="replace")


def _alive(pid: int) -> bool:
    """Return whether ``pid`` still runs once the supervised run has returned."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _python(code: str, *extra: str) -> tuple[str, ...]:
    """Return a Python child argv running ``code`` with LF newline normalization.

    WHY the reconfigure: Windows Python translates ``\\n`` to ``\\r\\n`` on text
    stdout and stderr, and these tests compare the child's text to literal LF, so
    the child turns its own newline translation off before running ``code``.
    WHY exec: the wrapper stays one line and ``exec`` accepts code that
    begins with a compound statement such as ``for``.
    """
    prefix = (
        "import sys; sys.stdout.reconfigure(newline='\\n'); "
        "sys.stderr.reconfigure(newline='\\n'); "
        f"exec({code!r})"
    )
    return (sys.executable, "-c", prefix, *extra)


def _never_expire(wait: stream.WaitExpired) -> NoReturn:
    """Fail a test whose lock watch expires when it should not."""
    raise AssertionError(f"unexpected lock watch expiry: {wait}")


def _ignore_wait(_elapsed: int) -> None:
    """Record nothing for a lock watch progress callback."""


"""The real sleep, captured before a test replaces the module clock."""
_REAL_SLEEP = time.sleep

"""How far the fake clock jumps when a suspended host resumes, in seconds."""
_JUMP_SECONDS = 600.0

"""How far one poll sleep advances the fake clock, in seconds."""
_POLL_STEP = 0.1


class _FakeClock:
    """A monotonic clock that advances one fixed step per poll sleep."""

    def __init__(self, *, jump_at: int | None = None) -> None:
        """Start at zero and jump once after the ``jump_at``-th sleep."""
        self._now = 0.0
        self._sleeps = 0
        self._jump_at = jump_at

    def monotonic(self) -> float:
        """Return the current reading."""
        return self._now

    def sleep(self, seconds: float) -> None:
        """Advance one step, or the one jump, and pause for ``seconds``."""
        self._sleeps += 1
        if self._jump_at is not None and self._sleeps == self._jump_at:
            self._now += _JUMP_SECONDS
        else:
            self._now += _POLL_STEP
        _REAL_SLEEP(seconds)


def _heartbeats(written: str, *, label: str = "rebuild") -> list[str]:
    """Return the plain heartbeat lines a stage wrote, without the row erase."""
    prefix = f"{label}: "
    return [
        plain
        for plain in (line.rsplit("\x1b[K", 1)[-1] for line in written.splitlines())
        if plain.startswith(prefix)
    ]


def _stage_progress(clock: _FakeClock, interval: float) -> Progress:
    """Return a rebuild-stage progress driven by ``clock``."""
    return Progress(
        Identity("rebuild", "rebuild"), interval=interval, clock=clock.monotonic
    )


def _uses_removed_captured_runner(source: str, filename: str) -> bool:
    """Return whether ``source`` imports or reaches for ``nucleus.core.process.run``."""
    module = ast.parse(source, filename=filename)
    bindings: dict[str, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "nucleus" or alias.name.startswith("nucleus."):
                    if alias.asname is not None:
                        bindings[alias.asname] = alias.name
                    else:
                        bindings[alias.name.split(".")[0]] = "nucleus"
        elif isinstance(node, ast.ImportFrom):
            if node.module == "nucleus.core.process":
                for alias in node.names:
                    if alias.name == "*" or alias.name == "run":
                        return True
            elif node.module == "nucleus.core":
                for alias in node.names:
                    if alias.name == "*":
                        bindings["process"] = "nucleus.core.process"
                    elif alias.name == "process":
                        bindings[alias.asname or alias.name] = "nucleus.core.process"

    def qualified(node: ast.expr) -> str | None:
        """Return the canonical dotted path of an expression when resolvable."""
        if isinstance(node, ast.Name):
            return bindings.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = qualified(node.value)
            return None if base is None else f"{base}.{node.attr}"
        return None

    for node in ast.walk(module):
        if (
            isinstance(node, (ast.Attribute, ast.Name))
            and qualified(node) == "nucleus.core.process.run"
        ):
            return True
    return False


def test_inventory_matcher_catches_removed_runner_import_forms() -> None:
    """The removal guard recognizes every import and attribute alias form."""
    samples = (
        "from nucleus.core.process import run\n",
        "from nucleus.core.process import run as r\nr()\n",
        "from nucleus.core import process\nprocess.run([])\n",
        "from nucleus.core import process as p\np.run([])\n",
        "from nucleus.core import *\nprocess.run([])\n",
        "import nucleus.core.process\nnucleus.core.process.run([])\n",
        "import nucleus.core.process as p\np.run([])\n",
        "import nucleus.core as c\nc.process.run([])\n",
    )
    for source in samples:
        assert _uses_removed_captured_runner(source, "sample.py"), source
    assert not _uses_removed_captured_runner(
        "import subprocess\nsubprocess.run([])\n", "sample.py"
    )


def test_no_production_module_imports_the_removed_captured_runner() -> None:
    """Production and skill modules no longer reach for ``nucleus.core.process.run``."""
    root = Path(__file__).resolve().parents[4]
    offenders: list[str] = []
    for folder in ("src", "scripts", ".agents"):
        for path in sorted((root / folder).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if _uses_removed_captured_runner(source, str(path)):
                offenders.append(str(path.relative_to(root)))
    assert offenders == []
    assert not hasattr(process, "run")


def test_live_line_reaches_console_before_child_exits(tmp_path: Path) -> None:
    """A live child's output is forwarded before the child exits."""
    gate = tmp_path / "release"
    ready = tmp_path / "ready"
    child = _python(
        "import pathlib, sys, time; "
        "sys.stdout.write('token\\n'); sys.stdout.flush(); "
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8'); "
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline: time.sleep(0.01)"
    )
    out = io.StringIO()
    result: list[process.Completed] = []
    runner = threading.Thread(
        target=lambda: result.append(
            stream.run(child, display=stream.Display.LIVE, label="test", out=out)
        )
    )
    runner.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if "test: token\n" in out.getvalue() and ready.exists():
                break
            time.sleep(0.01)
        assert "test: token\n" in out.getvalue()
        assert runner.is_alive()
        assert result == []
        gate.write_text("release", encoding="utf-8")
    finally:
        if runner.is_alive():
            gate.write_text("release", encoding="utf-8")
        runner.join(timeout=5)
    assert not runner.is_alive()
    assert result[0].stdout == "token\n"


def test_live_partial_write_flushes_completed_line_before_exit(
    tmp_path: Path,
) -> None:
    """A line assembled from partial writes reaches the console before exit."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    child = _python(
        "import pathlib, sys, time; "
        "sys.stdout.write('to'); sys.stdout.flush(); time.sleep(0.05); "
        "sys.stdout.write('ken'); print(flush=True); "
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8'); "
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline: time.sleep(0.01)"
    )
    out, err = io.StringIO(), io.StringIO()
    result: list[process.Completed] = []
    runner = threading.Thread(
        target=lambda: result.append(
            stream.run(
                child,
                display=stream.Display.LIVE,
                label="test",
                out=out,
                err=err,
            )
        )
    )
    runner.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if "test: token\n" in out.getvalue() and ready.exists():
                break
            time.sleep(0.01)
        assert out.getvalue() == "test: token\n"
        assert err.getvalue() == ""
        assert runner.is_alive()
        assert result == []
        gate.write_text("release", encoding="utf-8")
    finally:
        if runner.is_alive():
            gate.write_text("release", encoding="utf-8")
        runner.join(timeout=5)
    assert not runner.is_alive()
    assert result[0].stdout == "token\n"


def test_live_prefixes_every_forwarded_line_and_keeps_completed_raw() -> None:
    """Each live line carries the label while Completed keeps the raw child text."""
    argv = _python(
        "import sys; sys.stdout.write('one\\ntwo\\n'); sys.stderr.write('bad\\n')"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert out.getvalue() == "test: one\ntest: two\n"
    assert err.getvalue() == "test: bad\n"
    assert completed.stdout == "one\ntwo\n"
    assert completed.stderr == "bad\n"


def test_an_empty_label_forwards_the_line_unprefixed() -> None:
    """With an empty label the child's own label reaches the console verbatim."""
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        _python("print('ai: 2 models installed')"),
        display=stream.Display.LIVE,
        label="",
        stage="post-apply",
        report=stream.Report(frozenset({"post-apply"}), None),
        out=out,
        err=err,
    )
    assert out.getvalue() == "ai: 2 models installed\n"
    assert err.getvalue() == ""


def test_an_empty_label_writes_the_line_and_blank_lines_verbatim_to_the_log(
    tmp_path: Path,
) -> None:
    """An empty label logs the child's lines verbatim and prints nothing."""
    log = tmp_path / "apply.log"
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        _python("print('ai: 2 models installed'); print()"),
        display=stream.Display.LIVE,
        label="",
        stage="post-apply",
        report=stream.Report(frozenset(), log),
        out=out,
        err=err,
    )
    assert log.read_text(encoding="utf-8") == "ai: 2 models installed\n\n"
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_reap_reports_a_survivor_without_a_label_prefix() -> None:
    """An unlabelled survivor line starts at the fact rather than a colon."""

    class _Stuck:
        """A child whose wait never collects it."""

        pid = 4242

        def wait(self, timeout: float = 0.0) -> int:
            """Refuse to collect the child within the reap grace."""
            raise subprocess.TimeoutExpired((), timeout)

    err = io.StringIO()
    stream._reap(
        cast(subprocess.Popen[bytes], _Stuck()),
        label="",
        err_sink=err,
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
    )
    assert err.getvalue() == "process 4242 survived SIGKILL and was left behind\n"


def test_reap_reports_a_survivor_after_a_wait_is_interrupted_once() -> None:
    """A wait interrupted once still times out into the survivor report instead of aborting."""

    class _InterruptedStuck:
        """A child whose first wait is interrupted and whose retry times out."""

        pid = 4242

        def __init__(self) -> None:
            """Record each timeout the reap asks for."""
            self.waits: list[float] = []

        def wait(self, timeout: float = 0.0) -> int:
            """Raise the operator's interrupt once, then time out like an expired grace."""
            self.waits.append(timeout)
            if len(self.waits) == 1:
                raise KeyboardInterrupt
            raise subprocess.TimeoutExpired((), timeout)

    stuck = _InterruptedStuck()
    err = io.StringIO()
    try:
        stream._reap(
            cast(subprocess.Popen[bytes], stuck),
            label="apply",
            err_sink=err,
            paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        )
    except KeyboardInterrupt:
        pytest.fail("_reap let an interrupted wait abort the reap")
    assert (
        err.getvalue() == "apply: process 4242 survived SIGKILL and was left behind\n"
    )
    assert len(stuck.waits) == 2


def test_reap_collects_a_child_after_a_wait_is_interrupted_once() -> None:
    """A wait interrupted once is retried until the child is collected with no report."""
    child = subprocess.Popen((sys.executable, "-c", "pass"))
    real_wait = child.wait
    waits: list[float] = []

    class _InterruptedOnce:
        """A real child whose first wait is interrupted before collection."""

        pid = child.pid

        def wait(self, timeout: float = 0.0) -> int:
            """Interrupt the first wait, then collect the child for real."""
            waits.append(timeout)
            if len(waits) == 1:
                raise KeyboardInterrupt
            return real_wait(timeout=timeout)

    err = io.StringIO()
    try:
        try:
            stream._reap(
                cast(subprocess.Popen[bytes], _InterruptedOnce()),
                label="apply",
                err_sink=err,
                paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
            )
        except KeyboardInterrupt:
            pytest.fail("_reap let an interrupted wait abort the reap")
        assert err.getvalue() == ""
        assert child.poll() is not None
        assert len(waits) == 2
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_concurrent_streams_write_atomic_prefixed_lines() -> None:
    """Two concurrent live children never interleave a line body."""
    shared = io.StringIO()
    results: list[process.Completed] = []

    def run_child(tag: str) -> None:
        """Run one child writing numbered lines under ``tag``."""
        code = f"for i in range(30): print('{tag}' + str(i), flush=True)"
        results.append(
            stream.run(
                _python(code),
                display=stream.Display.LIVE,
                label=tag,
                out=shared,
                err=io.StringIO(),
            )
        )

    threads = [threading.Thread(target=run_child, args=(tag,)) for tag in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)
    lines = shared.getvalue().splitlines()
    expected = {f"a: a{i}" for i in range(30)} | {f"b: b{i}" for i in range(30)}
    assert len(lines) == 60
    assert set(lines) == expected
    assert len(results) == 2


class _SlowSink(io.StringIO):
    """A sink that holds each write open long enough for an unlocked writer to overlap it."""

    def __init__(self) -> None:
        """Start with no write in flight and no overlap counted."""
        super().__init__()
        self._guard = threading.Lock()
        self._active = 0
        self.overlaps = 0

    @override
    def write(self, text: str) -> int:
        """Yield mid-write and count any write another thread starts meanwhile."""
        with self._guard:
            self._active += 1
            if self._active > 1:
                self.overlaps += 1
        try:
            _REAL_SLEEP(0.005)
            return super().write(text)
        finally:
            with self._guard:
                self._active -= 1


def test_a_transient_row_never_overlaps_a_pumped_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hidden stage's row write and a live stage's line write never interleave."""
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = _SlowSink()

    def live() -> None:
        """Stream one live child's lines to the shared sink."""
        stream.run(
            _python(
                "import time\n"
                "for i in range(60):\n"
                "    print(f'b{i}', flush=True)\n"
                "    time.sleep(0.004)\n"
            ),
            display=stream.Display.LIVE,
            label="b",
            out=sink,
            err=sink,
        )

    def hidden() -> None:
        """Draw one hidden stage's transient rows to the same shared sink."""
        stream.run(
            _python(
                "import time\n"
                "for i in range(15):\n"
                "    print(f'building {i}', flush=True)\n"
                "    time.sleep(0.02)\n"
            ),
            display=stream.Display.LIVE,
            label="apply",
            stage="rebuild",
            report=stream.Report(frozenset(), None),
            progress=Progress(Identity("rebuild", "rebuild")),
            out=sink,
            err=sink,
        )

    threads = [threading.Thread(target=live), threading.Thread(target=hidden)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not any(thread.is_alive() for thread in threads)
    assert sink.overlaps == 0
    lines = [
        segment.rsplit("\r", 1)[-1].removeprefix("\x1b[K")
        for segment in sink.getvalue().split("\n")[:-1]
    ]
    assert set(lines) == {f"b: b{i}" for i in range(60)}


def test_live_partial_line_and_carriage_return_are_forwarded() -> None:
    """A partial line buffers until its terminator and a carriage return ends a line."""
    argv = _python(
        "import sys, time; "
        "out = sys.stdout; "
        "out.write('par'); out.flush(); time.sleep(0.05); "
        "out.write('tial\\nline1\\rline2\\r\\n'); out.flush()"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert out.getvalue() == "test: partial\ntest: line1\ntest: line2\n"
    assert completed.stdout == "partial\nline1\rline2\r\n"


def test_live_unterminated_line_reaches_output_at_eof() -> None:
    """An unterminated final line is prefixed and written when the pipe closes."""
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        _python("import sys; sys.stdout.write('tail')"),
        display=stream.Display.LIVE,
        label="test",
        out=out,
        err=err,
    )
    assert out.getvalue() == "test: tail\n"
    assert completed.stdout == "tail"


def test_live_split_utf8_chunk_keeps_the_character() -> None:
    """A UTF-8 character split across chunks is not replaced."""
    argv = _python(
        "import sys, time; "
        "raw = sys.stdout.buffer; "
        "raw.write(b'\\xc3'); raw.flush(); time.sleep(0.05); "
        "raw.write(b'\\xa9\\n'); raw.flush()"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert out.getvalue() == "test: \u00e9\n"
    assert completed.stdout == "\u00e9\n"


def test_live_forwards_stdout_and_stderr_to_separate_sinks() -> None:
    """Stdout lines reach the out sink and stderr lines reach the err sink."""
    argv = _python("import sys; sys.stdout.write('out\\n'); sys.stderr.write('bad\\n')")
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert out.getvalue() == "test: out\n"
    assert err.getvalue() == "test: bad\n"
    assert completed.stdout == "out\n"
    assert completed.stderr == "bad\n"


def test_live_argv_and_stdin_emit_only_labeled_child_output() -> None:
    """A live child with argv and stdin emits only its labeled output."""
    argv = _python("import sys; sys.stdin.read(); print('x')")
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        input="payload",
        out=out,
        err=err,
    )
    assert out.getvalue() == "test: x\n"
    assert err.getvalue() == ""
    combined = out.getvalue() + err.getvalue()
    assert "test: running" not in combined
    assert "test: stdin" not in combined
    assert completed.stdout == "x\n"


def test_hidden_requires_reason_and_emits_nothing() -> None:
    """A hidden child shows nothing but still returns its captured streams."""
    argv = _python(
        "import sys; sys.stdout.write('secret\\n'); sys.stderr.write('hidden\\n')"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.HIDDEN,
        label="test",
        reason=stream.HiddenReason.SECRET,
        out=out,
        err=err,
    )
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    assert completed.stdout == "secret\n"
    assert completed.stderr == "hidden\n"


def test_hidden_reason_is_required() -> None:
    """Hidden display without a reason is refused before spawn."""
    with pytest.raises(ValueError, match="hidden display needs a hidden reason"):
        stream.run(
            _python("pass"),
            display=stream.Display.HIDDEN,
            label="test",
            err=io.StringIO(),
        )


def test_live_never_prints_secret_argv_or_input() -> None:
    """A live child's argv and input never appear in console output."""
    argv = _python("import sys; sys.stdin.read()", "--secret-token-xyz")
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        input="hunter2-secret",
        out=out,
        err=err,
    )
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    combined = out.getvalue() + err.getvalue()
    assert "secret-token-xyz" not in combined
    assert "hunter2-secret" not in combined


def test_live_sets_pythonunbuffered_for_python_children() -> None:
    """A live piped child gets PYTHONUNBUFFERED unless the caller set it."""
    argv = _python(
        "import os, sys; sys.stdout.write(os.environ.get('PYTHONUNBUFFERED', '') + '\\n')"
    )
    out, err = io.StringIO(), io.StringIO()
    stream.run(argv, display=stream.Display.LIVE, label="test", out=out, err=err)
    assert out.getvalue() == "test: 1\n"
    custom_out = io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        env={"PYTHONUNBUFFERED": "custom"},
        out=custom_out,
        err=io.StringIO(),
    )
    assert custom_out.getvalue() == "test: custom\n"


def test_live_unset_env_removes_inherited_variables_and_merges_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named variables are dropped after the parent env and overrides merge."""
    monkeypatch.setenv("INHERITED_TO_DROP", "parent-value")
    out, err = io.StringIO(), io.StringIO()
    argv = _python(
        "import os; "
        "print(os.environ.get('INHERITED_TO_DROP', '<absent>')); "
        "print(os.environ.get('OVERRIDDEN', '<absent>'))"
    )
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        env={"OVERRIDDEN": "merged"},
        unset_env=("INHERITED_TO_DROP",),
        out=out,
        err=err,
    )
    assert out.getvalue() == "test: <absent>\ntest: merged\n"


def test_live_merge_writes_one_ordered_log_and_terminal_copy(
    tmp_path: Path,
) -> None:
    """A merged live child writes the same ordered prefixed lines to both sinks."""
    log = tmp_path / "nested" / "apply.log"
    argv = _python(
        "import sys; "
        "print('out', flush=True); "
        "sys.stderr.write('err\\n'); sys.stderr.flush()"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        log=log,
        merge=True,
        out=out,
        err=err,
    )
    assert out.getvalue() == "test: out\ntest: err\n"
    assert log.read_text(encoding="utf-8") == "test: out\ntest: err\n"
    assert completed.stdout == "out\nerr\n"
    assert completed.stderr == ""


def test_live_merge_keeps_a_character_the_terminal_cannot_show(
    tmp_path: Path,
) -> None:
    """The log keeps the child's bytes while an ascii terminal replaces the glyph.

    WHY the child's own stdio encoding: this process reads the child as UTF-8,
    but the child picks the encoding of its own stdout from the host, which is
    the ANSI code page when that stdout is a pipe. On Windows cp1252 has no
    U+2713, so the child died inside its own ``print`` and the forwarding this
    test names never ran. The variable is the documented override for the
    standard streams, so the child prints the same character on every host.
    """
    log = tmp_path / "apply.log"
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    stream.run(
        _python("print('done \u2713', flush=True)"),
        display=stream.Display.LIVE,
        label="test",
        log=log,
        env=env,
        merge=True,
        out=console,
        err=io.StringIO(),
    )
    console.flush()
    assert log.read_text(encoding="utf-8") == "test: done \u2713\n"
    assert buffer.getvalue() == b"test: done ?\n"


def test_timeout_kills_the_tree_and_names_argv_not_the_store_lock(
    tmp_path: Path,
) -> None:
    """A timeout ends the whole tree and reports the command, not a lock wait."""
    pidfile = tmp_path / "grandchild.pid"
    argv = _python(
        "import pathlib, subprocess, sys, time; "
        "p = subprocess.Popen((sys.executable, '-c', 'import time; time.sleep(30)')); "
        f"pathlib.Path({str(pidfile)!r}).write_text(str(p.pid), encoding='utf-8'); "
        "time.sleep(30)"
    )
    started = time.monotonic()
    with pytest.raises(TimeoutError) as raised:
        stream.run(
            argv,
            display=stream.Display.LIVE,
            label="test",
            timeout=0.5,
            err=io.StringIO(),
        )
    assert time.monotonic() - started < 10
    message = str(raised.value)
    assert message == f"timed out after 0.5s: {argv!r}"
    assert "store lock" not in message
    if sys.platform != "win32":
        # WHY POSIX only: os.kill(pid, 0) probes liveness on POSIX; the Windows
        # arm is covered by process.end_tree's taskkill test instead.
        pid = int(pidfile.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail(f"grandchild {pid} survived the timeout")


def test_grandchild_holding_pipe_does_not_block_return() -> None:
    """A grandchild holding the pipe open does not block the direct child's return."""
    argv = _python(
        "import subprocess, sys; "
        "subprocess.Popen((sys.executable, '-c', 'import time; time.sleep(10)')); "
        "sys.stdout.write('bye\\n'); sys.stdout.flush()"
    )
    started = time.monotonic()
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        out=io.StringIO(),
        err=io.StringIO(),
    )
    elapsed = time.monotonic() - started
    assert elapsed < 2.5
    assert completed.stdout == "bye\n"
    assert completed.returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="process_group is POSIX only")
def test_watch_child_stays_in_the_current_session_and_leads_its_own_group() -> None:
    """A watch child keeps this session and controlling tty but leads its own group."""
    argv = _python(
        "import os; "
        "print(int(os.getsid(os.getppid()) == os.getsid(0)), "
        "int(os.getpgrp() == os.getpid()))"
    )
    watch = stream.LockWatch(
        start_marker="never",
        end_marker=None,
        deadline=5,
        interval=1,
        on_wait=_ignore_wait,
        on_expire=_never_expire,
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        watch=watch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    same_session, own_group = (int(part) for part in completed.stdout.split())
    assert same_session == 1
    assert own_group == 1


def test_lock_watch_starts_only_on_marker_and_ends_on_first_line_after_marker() -> None:
    """The clock starts at the marker and ends at the first following other line."""
    argv = _python(
        "import sys; "
        "sys.stdout.write('idle\\nWAIT line\\nfinished\\n'); sys.stdout.flush()"
    )
    waits: list[int] = []
    ends: list[int] = []
    watch = stream.LockWatch(
        start_marker="WAIT",
        end_marker=None,
        deadline=5,
        interval=1,
        on_wait=waits.append,
        on_expire=_never_expire,
        on_end=ends.append,
    )
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        watch=watch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert waits == [0]
    assert len(ends) == 1
    assert ends[0] >= 0


def test_lock_watch_never_expires_without_the_start_marker() -> None:
    """A child that never prints the start marker never expires from the watch."""
    waits: list[int] = []
    watch = stream.LockWatch(
        start_marker="ABSENT",
        end_marker=None,
        deadline=1,
        interval=1,
        on_wait=waits.append,
        on_expire=_never_expire,
    )
    completed = stream.run(
        _python("import time; time.sleep(1.3)"),
        display=stream.Display.LIVE,
        label="test",
        watch=watch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert completed.returncode == 0
    assert waits == []


def test_lock_watch_reports_waited_seconds_deadline_and_last_output_age(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expiry ends the tree, reports the wait, and erases the progress line first."""
    argv = _python("import time; print('LOCK', flush=True); time.sleep(30)")
    waits: list[int] = []
    expired: list[stream.WaitExpired] = []
    snapshots: list[str] = []
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    err = io.StringIO()

    def expire(wait: stream.WaitExpired) -> NoReturn:
        """Record the expiry and the console it ran with, then end the run."""
        snapshots.append(err.getvalue())
        expired.append(wait)
        raise SystemExit(124)

    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker=None,
        deadline=1,
        interval=1,
        on_wait=waits.append,
        on_expire=expire,
    )
    started = time.monotonic()
    with pytest.raises(SystemExit) as raised:
        stream.run(
            argv,
            display=stream.Display.LIVE,
            label="test",
            stage="rebuild",
            report=stream.Report(frozenset(), None),
            progress=Progress(Identity("rebuild", "rebuild"), interval=10.0),
            watch=watch,
            out=io.StringIO(),
            err=err,
        )
    assert raised.value.code == 124
    assert time.monotonic() - started < 10
    assert "rebuild" in snapshots[0]
    assert "\r\x1b[K" in snapshots[0]
    assert "last output 0s ago" in snapshots[0]
    assert "  LOCK" in snapshots[0]
    assert "LOCK" in snapshots[0]
    assert "rebuild: LOCK" not in snapshots[0]
    assert snapshots[0].endswith("\r\x1b[K")
    assert waits[0] == 0
    assert len(expired) == 1
    assert expired[0].argv == argv
    assert expired[0].waited >= 1
    assert expired[0].deadline == 1
    assert expired[0].last_output_age >= 0.5


def test_lock_watch_expiry_drops_termination_output_before_and_after_callback() -> None:
    """Expiry stops forwarding before termination and never replays later output."""
    argv = _python(
        "import signal, sys, time\n"
        "sys.stdout.write('LOCK\\n'); sys.stdout.flush()\n"
        "def stop(*_args):\n"
        "    sys.stdout.write('released-out\\n'); sys.stdout.flush()\n"
        "    sys.stderr.write('released-err\\n'); sys.stderr.flush()\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(30)\n"
    )
    ends: list[int] = []
    out = io.StringIO()
    err = io.StringIO()
    snapshots: list[tuple[str, str]] = []

    def expire(_wait: stream.WaitExpired) -> NoReturn:
        """Snapshot the sinks at the callback and end the run."""
        snapshots.append((out.getvalue(), err.getvalue()))
        raise SystemExit(124)

    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker=None,
        deadline=1,
        interval=1,
        on_wait=_ignore_wait,
        on_expire=expire,
        on_end=ends.append,
    )
    with pytest.raises(SystemExit) as raised:
        stream.run(
            argv,
            display=stream.Display.LIVE,
            label="test",
            watch=watch,
            out=out,
            err=err,
        )
    assert raised.value.code == 124
    assert ends == []
    assert snapshots
    before_callback = snapshots[0][0] + snapshots[0][1]
    assert "test: LOCK\n" in snapshots[0][0]
    assert "test: released-out" not in before_callback
    assert "test: released-err" not in before_callback
    after_run = out.getvalue() + err.getvalue()
    assert "test: released-out" not in after_run
    assert "test: released-err" not in after_run


def test_lock_watch_zero_deadline_never_expires() -> None:
    """A zero deadline disables expiry while the wait still reports its start."""
    argv = _python(
        "import sys, time; "
        "sys.stdout.write('LOCK\\n'); sys.stdout.flush(); "
        "time.sleep(0.3); "
        "sys.stdout.write('more\\n'); sys.stdout.flush()"
    )
    waits: list[int] = []
    ends: list[int] = []
    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker=None,
        deadline=0,
        interval=1,
        on_wait=waits.append,
        on_expire=_never_expire,
        on_end=ends.append,
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        watch=watch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert completed.returncode == 0
    assert waits == [0]
    assert len(ends) == 1


def test_lock_watch_end_marker_ends_wait() -> None:
    """The configured end marker clears the deadline before it can expire."""
    argv = _python(
        "import sys, time; "
        "sys.stdout.write('LOCK\\nROOTS\\n'); sys.stdout.flush(); "
        "time.sleep(1.3); "
        "sys.stdout.write('done\\n'); sys.stdout.flush()"
    )
    waits: list[int] = []
    ends: list[int] = []
    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker="ROOTS",
        deadline=1,
        interval=1,
        on_wait=waits.append,
        on_expire=_never_expire,
        on_end=ends.append,
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        watch=watch,
        out=io.StringIO(),
        err=io.StringIO(),
    )
    assert completed.returncode == 0
    assert waits[0] == 0
    assert len(ends) == 1


def test_empty_argv_is_refused() -> None:
    """An empty argv is refused before spawn."""
    with pytest.raises(ValueError, match="argv"):
        stream.run((), display=stream.Display.LIVE, label="test")


def test_input_requires_pipe_stdio() -> None:
    """Input needs a piped stdio, so inherited or devnull stdin is refused."""
    for mode in (stream.Stdio.INHERIT, stream.Stdio.DEVNULL):
        with pytest.raises(ValueError, match="pipe"):
            stream.run(
                _python("pass"),
                display=stream.Display.LIVE,
                label="test",
                input="payload",
                stdio=mode,
            )


def test_merge_requires_pipe_stdio() -> None:
    """Merging stderr into stdout needs the piped stdio."""
    for mode in (stream.Stdio.INHERIT, stream.Stdio.DEVNULL):
        with pytest.raises(ValueError, match="pipe"):
            stream.run(
                _python("pass"),
                display=stream.Display.LIVE,
                label="test",
                merge=True,
                stdio=mode,
            )


def test_lock_watch_rejects_zero_interval() -> None:
    """A watch interval must be positive."""
    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker=None,
        deadline=1,
        interval=0,
        on_wait=_ignore_wait,
        on_expire=_never_expire,
    )
    with pytest.raises(ValueError, match="interval"):
        stream.run(
            _python("pass"),
            display=stream.Display.LIVE,
            label="test",
            watch=watch,
        )


def test_lock_watch_rejects_negative_deadline() -> None:
    """A watch deadline must not be negative."""
    watch = stream.LockWatch(
        start_marker="LOCK",
        end_marker=None,
        deadline=-1,
        interval=1,
        on_wait=_ignore_wait,
        on_expire=_never_expire,
    )
    with pytest.raises(ValueError, match="deadline"):
        stream.run(
            _python("pass"),
            display=stream.Display.LIVE,
            label="test",
            watch=watch,
        )


def test_stdio_inherit_prints_directly_without_capturing(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """An inherited child prints directly without capture or announcement."""
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        _python("import sys; sys.stdout.write('direct\\n')"),
        display=stream.Display.LIVE,
        label="test",
        stdio=stream.Stdio.INHERIT,
        out=out,
        err=err,
    )
    assert err.getvalue() == ""
    assert out.getvalue() == ""
    assert capfd.readouterr().out == "direct\n"
    assert completed.stdout == ""
    assert completed.stderr == ""


def test_forward_text_replaces_what_the_console_cannot_encode() -> None:
    """A check mark and a substituted byte reach an ascii console as text.

    WHY this console stands in for the host: a ``LANG=C`` Linux host and a
    Windows code page both encode as something a UTF-8 child's output may not
    fit, and the raw write raised after the child had done its work.
    """
    buffer = io.BytesIO()
    console = io.TextIOWrapper(buffer, encoding="ascii", newline="")
    stream.forward_text(console, "Pester 5.7.1 \u2713\n\ufffd\n")
    console.flush()
    assert buffer.getvalue() == b"Pester 5.7.1 ?\n?\n"


def test_a_real_invalid_utf8_child_is_replaced_without_crashing() -> None:
    """A child emitting invalid UTF-8 bytes is replaced and streamed without mocks."""
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        _python("import sys; sys.stdout.buffer.write(b'bad \\xff byte\\n')"),
        display=stream.Display.LIVE,
        label="test",
        out=out,
        err=err,
    )
    assert completed.returncode == 0
    assert completed.stdout == "bad \ufffd byte\n"
    assert out.getvalue() == "test: bad \ufffd byte\n"
    assert err.getvalue() == ""


def test_forward_text_leaves_a_sink_without_an_encoding_alone() -> None:
    """An in-memory sink records the text as text, with nothing to narrow."""
    sink = io.StringIO()
    stream.forward_text(sink, "\u2713\n")
    assert sink.getvalue() == "\u2713\n"


def test_check_enabled_raises_with_the_completed_record() -> None:
    """A checked failure carries the completed child through CommandFailed."""
    command = _python("import sys; sys.exit(3)")
    with pytest.raises(process.CommandFailed) as raised:
        stream.run(
            command,
            display=stream.Display.HIDDEN,
            label="test",
            reason=stream.HiddenReason.PROTOCOL,
            check=True,
        )
    completed = raised.value.completed
    assert completed.argv == command
    assert completed.returncode == 3
    assert completed.stdout == ""
    assert completed.stderr == ""
    assert raised.value.args == (str(raised.value),)


def test_report_hides_console_and_still_logs_every_line_immediately(
    tmp_path: Path,
) -> None:
    """A hidden report stage writes no console output while every line reaches the log."""
    log_path = tmp_path / "run.log"
    report = stream.Report(frozenset(), log_path)
    out, err = io.StringIO(), io.StringIO()
    argv = _python(
        "import sys; print('out one', flush=True); "
        "sys.stderr.write('err one\\n'); sys.stderr.flush(); "
        "print('out two', flush=True)"
    )
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        report=report,
        merge=True,
        out=out,
        err=err,
    )
    assert completed.returncode == 0
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    log_lines = log_path.read_text(encoding="utf-8").splitlines()
    assert log_lines == [
        "test: out one",
        "test: err one",
        "test: out two",
    ]


def test_report_shows_only_selected_stage_and_logs_all(tmp_path: Path) -> None:
    """A verbose stage prints live while an unselected stage only reaches the log."""
    log_path = tmp_path / "run.log"
    report = stream.Report.for_command(
        ("preflight", "rebuild"), ("preflight",), log_path
    )
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        _python("print('shown', flush=True)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="preflight",
        report=report,
        log=log_path,
        merge=True,
        out=out,
        err=err,
    )
    stream.run(
        _python("print('hidden', flush=True)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=report,
        merge=True,
        out=out,
        err=err,
    )
    assert out.getvalue() == "apply: shown\n"
    assert err.getvalue() == ""
    assert "hidden" not in out.getvalue()
    assert "hidden" not in err.getvalue()
    assert log_path.read_text(encoding="utf-8") == ("apply: shown\napply: hidden\n")


def test_report_rejects_unknown_and_empty_stage_tokens(tmp_path: Path) -> None:
    """Report construction refuses stage tokens that are empty, blank, or unknown."""
    log_path = tmp_path / "run.log"
    assert stream.Report.for_command(
        ("preflight", "rebuild"), "preflight,rebuild", log_path
    ).verbose_stages == frozenset({"preflight", "rebuild"})
    with pytest.raises(ValueError, match="unknown stage"):
        stream.Report.for_command(("preflight",), ("bogus",), log_path)
    with pytest.raises(ValueError, match="unknown stage"):
        stream.Report.for_command(("preflight",), "preflight,bogus", log_path)
    with pytest.raises(ValueError, match="empty"):
        stream.Report.for_command(("preflight",), ("",), log_path)
    with pytest.raises(ValueError, match="empty"):
        stream.Report.for_command(("preflight",), ("   ",), log_path)
    with pytest.raises(ValueError, match="empty"):
        stream.Report.for_command(("preflight",), "preflight,", log_path)
    with pytest.raises(ValueError, match="empty"):
        stream.Report.for_command(("preflight", ""), ("preflight",), log_path)


def test_hidden_child_failure_tail_is_bounded_and_names_log(
    tmp_path: Path,
) -> None:
    """A hidden failure emits one bounded tail naming the child, status, and log."""
    log_path = tmp_path / "run.log"
    report = stream.Report(frozenset(), log_path)
    argv = _python("import sys; [print(f'line-{i}') for i in range(30)]; sys.exit(1)")
    err = io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="apply",
        report=report,
        out=io.StringIO(),
        err=err,
    )
    lines = err.getvalue().splitlines()
    assert len(lines) == 21
    assert lines[0].startswith("apply: error: ")
    assert "status 1" in lines[0]
    assert shlex.join(argv) in lines[0]
    assert lines[0].endswith(f"status 1: {shlex.join(argv)}, log: {log_path}")
    assert lines[1:] == [f"apply: line-{i}" for i in range(10, 30)]

    long_argv = _python("import sys; sys.stdout.write('x' * 5000 + '\\n'); sys.exit(1)")
    long_err = io.StringIO()
    stream.run(
        long_argv,
        display=stream.Display.LIVE,
        label="apply",
        report=stream.Report(frozenset(), tmp_path / "long.log"),
        out=io.StringIO(),
        err=long_err,
    )
    text = long_err.getvalue()
    assert "x" * 4096 in text
    assert "x" * 4097 not in text


def test_logless_report_emits_bounded_failure_tail_and_hint() -> None:
    """A hidden failure without a log still emits a bounded tail and the hint."""
    hint = "run again with --verbose for full output"
    report = stream.Report.for_command(("deps",), (), None, failure_hint=hint)
    assert report.failure_hint == hint
    argv = _python("import sys; [print(f'line-{i}') for i in range(30)]; sys.exit(1)")
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="bootstrap",
        stage="deps",
        report=report,
        out=out,
        err=err,
    )
    assert out.getvalue() == ""
    lines = err.getvalue().splitlines()
    assert len(lines) == 22
    assert lines[0].startswith("bootstrap: error: ")
    assert "status 1" in lines[0]
    assert shlex.join(argv) in lines[0]
    assert "log:" not in lines[0]
    assert lines[1:21] == [f"bootstrap: line-{i}" for i in range(10, 30)]
    assert lines[21] == f"bootstrap: {hint}"

    long_argv = _python("import sys; sys.stdout.write('x' * 5000 + '\\n'); sys.exit(1)")
    long_err = io.StringIO()
    stream.run(
        long_argv,
        display=stream.Display.LIVE,
        label="bootstrap",
        stage="deps",
        report=report,
        out=io.StringIO(),
        err=long_err,
    )
    text = long_err.getvalue()
    assert "x" * 4096 in text
    assert "x" * 4097 not in text
    assert text.splitlines()[-1] == f"bootstrap: {hint}"


def test_hidden_failure_tail_omits_an_empty_label(tmp_path: Path) -> None:
    """An unlabelled hidden failure starts at its level and keeps raw tail lines."""
    hint = "run again with --verbose for full output"
    log_path = tmp_path / "run.log"
    report = stream.Report.for_command(("deps",), (), log_path, failure_hint=hint)
    argv = _python("import sys; print('child line'); sys.exit(1)")
    err = io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="",
        stage="deps",
        report=report,
        out=io.StringIO(),
        err=err,
    )
    assert err.getvalue().splitlines() == [
        f"error: hidden child failed with status 1: {shlex.join(argv)}, log: {log_path}",
        "child line",
        hint,
    ]


def test_logless_report_summary_omits_log_path() -> None:
    """A hidden failure with no log names the child and status without a log suffix."""
    report = stream.Report.for_command(("deps",), (), None)
    assert report.failure_hint is None
    argv = _python("import sys; sys.exit(2)")
    err = io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="bootstrap",
        stage="deps",
        report=report,
        out=io.StringIO(),
        err=err,
    )
    assert err.getvalue() == (
        f"bootstrap: error: hidden child failed with status 2: {shlex.join(argv)}\n"
    )


def test_equal_log_and_report_path_writes_hidden_line_once(tmp_path: Path) -> None:
    """One file named as both log and report log receives one copy per hidden line."""
    log_path = tmp_path / "apply.log"
    report = stream.Report(frozenset(), log_path)
    argv = _python(
        "import sys; print('one', flush=True); print('two', flush=True); sys.exit(1)"
    )
    err = io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="apply",
        report=report,
        log=log_path,
        out=io.StringIO(),
        err=err,
    )
    assert completed.returncode == 1
    assert log_path.read_text(encoding="utf-8") == "apply: one\napply: two\n"
    assert err.getvalue().count(str(log_path)) == 1


def test_relative_log_and_absolute_report_path_writes_hidden_line_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative log and absolute report log naming one file receive one hidden line."""
    monkeypatch.chdir(tmp_path)
    report = stream.Report(frozenset(), tmp_path / "run.log")
    argv = _python("import sys; print('hidden', flush=True); sys.exit(1)")
    err = io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.LIVE,
        label="apply",
        cwd=tmp_path,
        report=report,
        log=Path("run.log"),
        out=io.StringIO(),
        err=err,
    )
    assert completed.returncode == 1
    assert (tmp_path / "run.log").read_text(encoding="utf-8") == "apply: hidden\n"
    assert err.getvalue().count(str(tmp_path / "run.log")) == 1


def test_hidden_protocol_and_background_do_not_auto_emit_tail(
    tmp_path: Path,
) -> None:
    """Explicit protocol and background hidden runs emit no failure summary."""
    argv = _python("import sys; print('quiet'); sys.exit(1)")
    for reason in (stream.HiddenReason.PROTOCOL, stream.HiddenReason.BACKGROUND):
        log_path = tmp_path / f"{reason.value}.log"
        report = stream.Report(
            frozenset(), log_path, failure_hint="run again with --verbose"
        )
        out, err = io.StringIO(), io.StringIO()
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            reason=reason,
            label="test",
            report=report,
            out=out,
            err=err,
        )
        assert completed.returncode == 1
        assert out.getvalue() == ""
        assert err.getvalue() == ""
        if reason is stream.HiddenReason.PROTOCOL:
            assert not log_path.exists()
        else:
            assert log_path.read_text(encoding="utf-8") == "test: quiet\n"


def test_a_hidden_protocol_answer_never_reaches_the_run_log(
    tmp_path: Path,
) -> None:
    """A hidden protocol child answers a machine, so the run log never opens."""
    log_path = tmp_path / "run.log"
    report = stream.Report(frozenset(), log_path)
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        _python("print('answer', flush=True)"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.PROTOCOL,
        label="test",
        report=report,
        out=out,
        err=err,
    )
    assert completed.returncode == 0
    assert completed.stdout == "answer\n"
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    assert not log_path.exists()


def test_a_hidden_background_step_still_reaches_the_run_log(
    tmp_path: Path,
) -> None:
    """A hidden background child is archived, so its line is appended."""
    log_path = tmp_path / "run.log"
    log_path.touch()
    report = stream.Report(frozenset(), log_path)
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        _python("print('refresh', flush=True)"),
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.BACKGROUND,
        label="test",
        report=report,
        out=out,
        err=err,
    )
    assert completed.returncode == 0
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    assert log_path.read_text(encoding="utf-8") == "test: refresh\n"


def test_a_hidden_stage_prints_a_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A live child in a hidden stage draws its line and reports a heartbeat."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    result = stream.run(
        _python("import time; print('building', flush=True); time.sleep(0.6)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 0.2),
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    assert result.ok
    assert result.stdout == "building\n"
    assert "apply: building\n" not in written
    assert any(
        f"\r\x1b[K{frame} rebuild" in written for frame in output.UTF8_GLYPHS.spinner
    )
    assert "  building" in written
    # WHY from the row that shows the child's text: the child is a real process,
    # so a heartbeat can legitimately fire before it prints and correctly report
    # "no output yet"; only the heartbeats after its text must name its age.
    heartbeats = _heartbeats(written[written.index("  building") :])
    assert heartbeats
    assert all("last output " in line for line in heartbeats)


def test_the_heartbeat_line_uses_the_label_formatter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The heartbeat renders its label through the shared stream formatter."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setattr(output, "terminal_columns", lambda _stream: 80)
    monkeypatch.setenv("FORCE_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; time.sleep(0.6)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 0.01),
        out=sink,
        err=sink,
    )
    heartbeats = [
        line.rsplit("\x1b[K", 1)[-1]
        for line in sink.getvalue().splitlines()
        if line.rsplit("\x1b[K", 1)[-1].startswith("\x1b[1m\x1b[36mrebuild\x1b[0m: ")
    ]
    assert heartbeats
    assert heartbeats[0].startswith("\x1b[1m\x1b[36mrebuild\x1b[0m: \x1b[2m")


def test_a_clock_jump_reports_one_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single leap of the clock, as a resumed host sees, prints one heartbeat."""
    clock = _FakeClock(jump_at=5)
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; print('building', flush=True); time.sleep(0.6)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 10.0),
        out=sink,
        err=sink,
    )
    heartbeats = _heartbeats(sink.getvalue())
    assert len(heartbeats) == 1


def test_a_hidden_stage_uses_the_default_heartbeat_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hidden stage with a default Progress heartbeats every 15 seconds."""
    now = 0.0

    def monotonic() -> float:
        """Return the fake clock reading."""
        return now

    def sleep(seconds: float) -> None:
        """Advance the fake clock one interval per poll and pause briefly."""
        nonlocal now
        now += 15.0
        # WHY short real pauses for the first two polls: the child must stay
        # alive long enough for both 15-second heartbeats to land.
        _REAL_SLEEP(0.001 if now <= 30.0 else seconds)

    monkeypatch.setattr(stream.time, "monotonic", monotonic)
    monkeypatch.setattr(stream.time, "sleep", sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; time.sleep(0.1)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=Progress(Identity("rebuild", "rebuild"), clock=monotonic),
        out=sink,
        err=sink,
    )
    heartbeats = _heartbeats(sink.getvalue())
    assert heartbeats[:2] == [
        "rebuild: 15s, no output yet",
        "rebuild: 30s, no output yet",
    ]


def test_a_shown_stage_gets_no_heartbeat() -> None:
    """A stage the report shows streams its child and reports no heartbeat."""
    out, err = io.StringIO(), io.StringIO()
    stream.run(
        _python("print('chatty', flush=True)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset({"rebuild"}), None),
        progress=Progress(Identity("rebuild", "rebuild"), interval=0.01),
        out=out,
        err=err,
    )
    assert out.getvalue() == "apply: chatty\n"
    assert "rebuild: " not in out.getvalue()
    assert err.getvalue() == ""


def test_a_hidden_stage_without_progress_draws_no_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a caller Progress a hidden stage draws no row and no heartbeat."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; print('building', flush=True); time.sleep(0.2)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        out=sink,
        err=sink,
    )
    assert sink.getvalue() == ""


def test_a_silent_hidden_stage_reports_no_output_yet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hidden stage whose child never writes reports that it has no output yet."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; time.sleep(0.6)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 0.2),
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    heartbeats = _heartbeats(written)
    assert heartbeats
    assert all("no output yet" in line for line in heartbeats)
    assert "last output" not in written
    assert any(
        f"\r\x1b[K{frame} rebuild" in written for frame in output.UTF8_GLYPHS.spinner
    )


def test_a_silent_hidden_stage_redraws_the_row_and_heartbeats_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent child animates the row as the clock moves and heartbeats once at 15s."""

    def advance(_seconds: float) -> None:
        """Advance one spinner frame per poll and release the child on the heartbeat."""
        nonlocal now
        now += 1.0 / output.SPINNER_HZ
        if not release.exists() and "15s, no output yet" in sink.getvalue():
            release.write_text("release", encoding="utf-8")
        _REAL_SLEEP(0.001)

    now = 0.0
    release = tmp_path / "release"
    sink = io.StringIO()
    monkeypatch.setattr(stream.time, "monotonic", lambda: now)
    monkeypatch.setattr(stream.time, "sleep", advance)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    stream.run(
        _python(
            "import pathlib, time; "
            "deadline = time.monotonic() + 5\n"
            f"while not pathlib.Path({str(release)!r}).exists() "
            "and time.monotonic() < deadline: time.sleep(0.01)"
        ),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=Progress(
            Identity("rebuild", "rebuild"), interval=15.0, clock=lambda: now
        ),
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    rows = [
        segment
        for segment in written.split("\r\x1b[K")
        if segment and segment[0] in output.UTF8_GLYPHS.spinner
    ]
    glyphs = [row[0] for row in rows]
    assert len(glyphs) >= 3
    order = output.UTF8_GLYPHS.spinner
    for index in range(1, len(glyphs)):
        assert order[(order.index(glyphs[index - 1]) + 1) % len(order)] == glyphs[index]
    assert _heartbeats(written) == ["rebuild: 15s, no output yet"]


def test_the_row_and_heartbeat_name_the_running_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hidden stage whose progress entered a step names it in the row and heartbeat."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    progress = _stage_progress(clock, 0.2)
    progress.enter_step(Identity("switch", "switch configuration"))
    stream.run(
        _python("import time; print('building', flush=True); time.sleep(0.6)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=progress,
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    assert any(
        f"\r\x1b[K{frame} switch configuration" in written
        for frame in output.UTF8_GLYPHS.spinner
    )
    heartbeats = _heartbeats(written, label="switch configuration")
    assert heartbeats
    assert any("last output " in line for line in heartbeats)


def test_a_shown_stage_adopts_a_live_progress_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A visible stage that opted into ``live`` draws the row while its child streams."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    out, err = io.StringIO(), io.StringIO()
    result = stream.run(
        _python("import time; print('chatty', flush=True); time.sleep(0.2)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset({"rebuild"}), None),
        progress=Progress(
            Identity("rebuild", "rebuild"),
            interval=3600.0,
            clock=clock.monotonic,
            live=True,
        ),
        out=out,
        err=err,
    )
    assert result.ok
    assert out.getvalue() == "apply: chatty\n"
    assert "\r\x1b[K⠋ rebuild" in err.getvalue()
    assert "  chatty" in err.getvalue()


class _OrderedTerminal(io.StringIO):
    """A terminal buffer that appends every write to a shared timeline."""

    def __init__(self, name: str, timeline: list[tuple[str, str]]) -> None:
        """Bind the buffer to its stream name and the shared timeline."""
        super().__init__()
        self._name = name
        self._timeline = timeline

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True

    @override
    def write(self, text: str) -> int:
        """Record the write in the timeline and store it."""
        self._timeline.append((self._name, text))
        return super().write(text)


def test_a_stdout_line_erases_the_stderr_row_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A forwarded stdout line erases a transient row drawn on the distinct stderr tty."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setenv("NO_COLOR", "1")
    timeline: list[tuple[str, str]] = []
    out = _OrderedTerminal("out", timeline)
    err = _OrderedTerminal("err", timeline)
    release = tmp_path / "release"

    def sleep(seconds: float) -> None:
        """Advance the clock and release the child once the row is on stderr."""
        clock.sleep(seconds)
        if not release.exists() and "last output " in err.getvalue():
            release.write_text("release", encoding="utf-8")

    monkeypatch.setattr(stream.time, "sleep", sleep)
    stream.run(
        _python(
            "import pathlib, sys, time; "
            "sys.stdout.write('building'); sys.stdout.flush(); "
            "deadline = time.monotonic() + 5\n"
            f"while not pathlib.Path({str(release)!r}).exists() "
            "and time.monotonic() < deadline: time.sleep(0.01)\n"
            "sys.stdout.write('\\nready line\\n'); sys.stdout.flush()"
        ),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset({"rebuild"}), None),
        progress=Progress(
            Identity("rebuild", "rebuild"),
            interval=3600.0,
            clock=clock.monotonic,
            live=True,
        ),
        out=out,
        err=err,
    )
    assert "last output " in err.getvalue()
    assert "rebuild" not in out.getvalue()
    assert out.getvalue() == "apply: building\napply: ready line\n"
    forward = timeline.index(("out", "apply: building\n"))
    erase = timeline.index(("err", "\r\x1b[K"))
    assert erase < forward


def test_a_partial_line_counts_as_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child writing without a terminator has produced output, so the age is real."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    sink = io.StringIO()
    release = tmp_path / "release"
    seen = threading.Event()
    original_raw = Progress.raw

    def record_raw(progress: Progress, text: str) -> None:
        """Record that a pump read the child's bytes."""
        original_raw(progress, text)
        seen.set()

    monkeypatch.setattr(Progress, "raw", record_raw)

    def sleep(seconds: float) -> None:
        """Hold the fake clock until the pump sees the bytes, then release after the heartbeat."""
        # WHY the held clock and the release gate: the heartbeat advances on fake
        # poll counts, so only the child's own bytes and the heartbeat's line may
        # decide when the fake clock moves and when the child ends.
        if not seen.is_set():
            _REAL_SLEEP(seconds)
            return
        clock.sleep(seconds)
        if not release.exists() and "last output " in sink.getvalue():
            release.write_text("release", encoding="utf-8")

    monkeypatch.setattr(stream.time, "sleep", sleep)
    stream.run(
        _python(
            "import pathlib, sys, time; "
            "sys.stdout.write('building'); sys.stdout.flush(); "
            "deadline = time.monotonic() + 5\n"
            f"while not pathlib.Path({str(release)!r}).exists() "
            "and time.monotonic() < deadline: time.sleep(0.01)"
        ),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 1.0),
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    assert "last output 0s ago" in written
    assert "  building" in written
    assert ", no output yet" not in written


def test_the_transient_line_is_cleared_when_the_run_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hidden stage erases its transient line before the run returns."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    stream.run(
        _python("import time; print('building', flush=True); time.sleep(0.2)"),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 3600.0),
        out=sink,
        err=sink,
    )
    value = sink.getvalue()
    assert value.startswith("\r\x1b[K")
    assert value[4] in output.UTF8_GLYPHS.spinner
    assert " rebuild  0s  last output 0s ago  building\r\x1b[K" in value
    assert value.endswith("\r\x1b[K")


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_an_interrupt_clears_the_transient_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hidden stage erases its transient line before an interrupt leaves the run."""
    sink = io.StringIO()
    started = time.monotonic()

    def interrupt(seconds: float) -> None:
        """Raise the operator's interrupt once the transient line is drawn."""
        if "building" in sink.getvalue() or time.monotonic() - started > 10:
            raise KeyboardInterrupt
        _REAL_SLEEP(seconds)

    monkeypatch.setattr(stream.time, "sleep", interrupt)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    with pytest.raises(KeyboardInterrupt):
        stream.run(
            _python("import time; print('building', flush=True); time.sleep(60)"),
            display=stream.Display.LIVE,
            label="test",
            stage="rebuild",
            report=stream.Report(frozenset(), None),
            progress=Progress(Identity("rebuild", "rebuild"), interval=3600.0),
            out=sink,
            err=sink,
        )
    written = sink.getvalue()
    assert written.startswith("\r\x1b[K")
    assert " rebuild  0s  last output 0s ago  building\r\x1b[K" in written


def test_timeout_erases_the_progress_row_before_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timeout clears the transient row before the child is ended."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    sink = io.StringIO()
    with pytest.raises(TimeoutError):
        stream.run(
            _python("import time; print('building', flush=True); time.sleep(30)"),
            display=stream.Display.LIVE,
            label="apply",
            stage="rebuild",
            report=stream.Report(frozenset(), None),
            timeout=5.0,
            progress=_stage_progress(clock, 3600.0),
            out=sink,
            err=sink,
        )
    written = sink.getvalue()
    assert any(
        f"\r\x1b[K{frame} rebuild" in written for frame in output.UTF8_GLYPHS.spinner
    )
    assert written.endswith("\r\x1b[K")


def test_a_failed_hidden_stage_erases_the_line_before_the_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hidden child that fails clears the transient line before its summary."""
    sink = io.StringIO()
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    monkeypatch.setenv("NO_COLOR", "1")
    completed = stream.run(
        _python(
            "import sys, time; print('boom', flush=True); time.sleep(0.1); sys.exit(1)"
        ),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=Progress(Identity("rebuild", "rebuild"), interval=3600.0),
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    assert completed.returncode == 1
    assert written.startswith("\r\x1b[K")
    assert " rebuild  0s  last output 0s ago  boom\r\x1b[K" in written
    assert "\r\x1b[Kapply: error: hidden child failed with status 1: " in written
    assert written.endswith("apply: boom\n")


def test_a_lock_wait_erases_the_line_before_its_notice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each lock-wait callback writes on a cleared line, not over the progress line."""
    clock = _FakeClock()
    monkeypatch.setattr(stream.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(stream.time, "sleep", clock.sleep)
    monkeypatch.setattr(output, "_is_terminal", lambda _stream: True)
    sink = io.StringIO()

    def waiting(elapsed: int) -> None:
        """Write the notice a lock watch reports."""
        sink.write(f"wait: {elapsed}\n")

    watch = stream.LockWatch(
        start_marker="waiting for the lock",
        end_marker=None,
        deadline=0,
        interval=1,
        on_wait=waiting,
        on_expire=_never_expire,
    )
    stream.run(
        _python(
            "import time; print('building', flush=True); time.sleep(0.1); "
            "print('waiting for the lock', flush=True); time.sleep(1.2)"
        ),
        display=stream.Display.LIVE,
        label="apply",
        stage="rebuild",
        report=stream.Report(frozenset(), None),
        progress=_stage_progress(clock, 3600.0),
        watch=watch,
        out=sink,
        err=sink,
    )
    written = sink.getvalue()
    assert "\r\x1b[Kwait: 0\n" in written
    assert "\r\x1b[Kwait: 1\n" in written
    assert "lockwait: " not in written


def test_secret_hidden_result_never_enters_log_or_tail(tmp_path: Path) -> None:
    """A secret hidden child stays out of the report log and failure summary."""
    log_path = tmp_path / "secret.log"
    report = stream.Report(
        frozenset(), log_path, failure_hint="run again with --verbose"
    )
    argv = _python("import sys; print('secret-token'); sys.exit(1)")
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv,
        display=stream.Display.HIDDEN,
        reason=stream.HiddenReason.SECRET,
        label="test",
        report=report,
        out=out,
        err=err,
    )
    assert completed.returncode == 1
    assert completed.stdout == "secret-token\n"
    assert out.getvalue() == ""
    assert err.getvalue() == ""
    assert not log_path.exists()


def test_hidden_display_rejects_log(tmp_path: Path) -> None:
    """A hidden child may not also write a log file."""
    log_path = tmp_path / "hidden.log"
    with pytest.raises(ValueError, match="hidden display cannot write a log"):
        stream.run(
            _python("pass"),
            display=stream.Display.HIDDEN,
            label="test",
            reason=stream.HiddenReason.SECRET,
            log=log_path,
        )
    assert not log_path.exists()


def test_split_crlf_does_not_emit_a_blank_line() -> None:
    """A CRLF split across two reads ends one line rather than a blank one."""
    out, err = io.StringIO(), io.StringIO()
    argv = _python(
        "import sys, time; "
        "sys.stdout.write('split\\r'); sys.stdout.flush(); time.sleep(0.2); "
        "sys.stdout.write('\\n'); sys.stdout.flush()"
    )
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert out.getvalue() == "test: split\n"
    assert completed.stdout == "split\r\n"


class _BlockingCloseRaw:
    """A raw read end whose close waits until released."""

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        """Record close attempts and wait for release before returning."""
        self._started = started
        self._release = release
        self.close_calls = 0

    def close(self) -> None:
        """Signal that close began, then block until released."""
        self.close_calls += 1
        self._started.set()
        self._release.wait(timeout=10)


class _BlockedReader:
    """A pipe reader blocked in read1 with a raw end that blocks on close."""

    def __init__(self, read_release: threading.Event, raw: _BlockingCloseRaw) -> None:
        """Hold the read release event and expose the blocking raw end."""
        self._read_release = read_release
        self.raw = raw

    def read1(self, _size: int) -> bytes:
        """Block until released, then report EOF."""
        self._read_release.wait(timeout=10)
        return b""


class _ReleasingReader:
    """A pipe reader that yields a late chunk only after release."""

    def __init__(self, release: threading.Event) -> None:
        """Hold the release event and start at the first read."""
        self._release = release
        self._reads = 0

    def read1(self, _size: int) -> bytes:
        """Yield an early line, then wait to yield a late one."""
        self._reads += 1
        if self._reads == 1:
            return b"early\n"
        if self._reads == 2:
            self._release.wait(timeout=5)
            return b"late\n"
        return b""


class _StrictLog(io.StringIO):
    """A log that counts any write attempted after it was closed."""

    def __init__(self) -> None:
        """Start open with no late writes recorded."""
        super().__init__()
        self.closed_for_business = False
        self.late_writes = 0

    @override
    def write(self, text: str) -> int:
        """Record and refuse a write attempted after closing."""
        if self.closed_for_business:
            self.late_writes += 1
            raise ValueError("write to closed log")
        return super().write(text)


def test_late_bytes_after_finish_are_dropped_not_written_to_closed_log() -> None:
    """A stopped pump drops bytes that arrive after its log has closed."""
    release = threading.Event()
    log = _StrictLog()
    # WHY: the pump only reads through read1, which the test reader provides;
    # a real pipe would make the release timing nondeterministic.
    reader = cast(io.BufferedReader, _ReleasingReader(release))
    pump = stream._Pump(
        reader,
        sink=None,
        log_handle=log,
        report_handle=None,
        label="test",
        watcher=None,
        state=Activity(),
        raw=[],
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        tail=None,
    )
    thread = threading.Thread(target=pump.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and log.getvalue() != "test: early\n":
            time.sleep(0.01)
        assert log.getvalue() == "test: early\n"
        pump.stop()
        log.closed_for_business = True
        log.close()
        release.set()
        thread.join(timeout=5)
    finally:
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert log.late_writes == 0


def test_finish_pumps_does_not_wait_for_blocking_raw_close() -> None:
    """_finish_pumps returns within the grace bounds while the raw close blocks."""
    read_release = threading.Event()
    close_started = threading.Event()
    close_release = threading.Event()
    raw = _BlockingCloseRaw(close_started, close_release)
    reader = cast(io.BufferedReader, _BlockedReader(read_release, raw))
    pump = stream._Pump(
        reader,
        sink=None,
        log_handle=None,
        report_handle=None,
        label="test",
        watcher=None,
        state=Activity(),
        raw=[],
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        tail=None,
    )
    thread = threading.Thread(target=pump.run, daemon=True)
    thread.start()
    finisher = threading.Thread(
        target=stream._finish_pumps, args=([(pump, thread, reader)],), daemon=True
    )
    started = time.monotonic()
    finisher.start()
    try:
        finisher.join(timeout=2.5)
        elapsed = time.monotonic() - started
        assert not finisher.is_alive()
        assert elapsed < 2.5
        assert close_started.wait(timeout=1.0)
        assert not close_release.is_set()
        assert raw.close_calls == 1
    finally:
        read_release.set()
        close_release.set()
        thread.join(timeout=5)
        finisher.join(timeout=5)
    assert not thread.is_alive()


def _log_bytes(path: Path, *, shared: bool) -> bytes:
    """Write :data:`_LOG_LINES` through a log for ``path`` and return the file's bytes."""
    held = logs_settings.claim(path, "test") if shared else None
    handle = stream._open_log(path)
    try:
        for line in _LOG_LINES:
            handle.write(line)
        handle.flush()
    finally:
        handle.close()
        if held is not None:
            held.close()
    return path.read_bytes()


def test_the_fallback_log_writes_the_bytes_the_shared_log_writes(
    tmp_path: Path,
) -> None:
    """A log with no capping run log behind it holds the bytes a capped one holds."""
    shared = _log_bytes(tmp_path / "shared.log", shared=True)
    fallback = _log_bytes(tmp_path / "fallback.log", shared=False)
    # WHY the expected bytes as well: neither a line that ends in a bare newline
    # nor a line that ends in nothing may pick up a terminator of its own.
    assert shared == fallback == "".join(_LOG_LINES).encode("utf-8")


def test_the_fallback_log_matches_the_shared_log_where_linesep_translates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fallback holds the shared bytes on a platform whose separator is CRLF."""
    # WHY the reference io implementation with a patched separator: ``_io``
    # translates to the separator built into the platform, so the pure-Python
    # ``_pyio`` reading an ``os.linesep`` of CRLF is how a translating platform is
    # reproduced here, and both logs then open through it.
    pyio = importlib.import_module("_pyio")
    monkeypatch.setattr(os, "linesep", "\r\n")
    monkeypatch.setattr(pathlib, "io", pyio)
    shared = _log_bytes(tmp_path / "shared.log", shared=True)
    fallback = _log_bytes(tmp_path / "fallback.log", shared=False)
    assert shared == fallback == "".join(_LOG_LINES).encode("utf-8")


def test_log_open_failure_leaves_no_child_running(tmp_path: Path) -> None:
    """An unusable log path fails before the child is spawned."""
    directory = tmp_path / "not-a-file"
    directory.mkdir()
    marker = tmp_path / "ran"
    argv = _python(
        "import pathlib; "
        f"pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')"
    )
    report = stream.Report(frozenset(), directory)
    with pytest.raises(OSError):
        stream.run(argv, display=stream.Display.LIVE, label="test", report=report)
    assert not marker.exists()
    with pytest.raises(OSError):
        stream.run(argv, display=stream.Display.LIVE, label="test", log=directory)
    assert not marker.exists()


def test_report_log_is_flushed_before_child_returns(tmp_path: Path) -> None:
    """A hidden child's line reaches the report log while the child still waits."""
    ready = tmp_path / "ready"
    gate = tmp_path / "gate"
    log_path = tmp_path / "nested" / "run.log"
    report = stream.Report(frozenset(), log_path)
    code = (
        "import pathlib, sys, time\n"
        "sys.stdout.write('first\\n'); sys.stdout.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok', encoding='utf-8')\n"
        "deadline = time.monotonic() + 5\n"
        f"while not pathlib.Path({str(gate)!r}).exists() "
        "and time.monotonic() < deadline: time.sleep(0.01)\n"
    )
    out, err = io.StringIO(), io.StringIO()
    results: list[process.Completed] = []
    runner = threading.Thread(
        target=lambda: results.append(
            stream.run(
                _python(code),
                display=stream.Display.LIVE,
                label="test",
                report=report,
                out=out,
                err=err,
            )
        )
    )
    runner.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (
                ready.exists()
                and log_path.exists()
                and log_path.read_text(encoding="utf-8") == "test: first\n"
            ):
                break
            time.sleep(0.01)
        assert log_path.read_text(encoding="utf-8") == "test: first\n"
        assert runner.is_alive()
        assert results == []
        gate.write_text("release", encoding="utf-8")
    finally:
        if runner.is_alive():
            gate.write_text("release", encoding="utf-8")
        runner.join(timeout=5)
    assert not runner.is_alive()
    assert results[0].stdout == "first\n"
    assert out.getvalue() == ""
    assert err.getvalue() == ""


def test_force_color_bolds_stream_label_and_preserves_plain_when_redirected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FORCE_COLOR bolds stream labels while a redirect without it stays plain."""
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR", "TERM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    argv = _python(
        "import sys; sys.stdout.write('token\\n'); sys.stderr.write('warn\\n')"
    )
    out, err = io.StringIO(), io.StringIO()
    stream.run(argv, display=stream.Display.LIVE, label="test", out=out, err=err)
    assert out.getvalue() == "test: token\n"
    assert err.getvalue() == "test: warn\n"
    monkeypatch.setenv("FORCE_COLOR", "1")
    colour_out, colour_err = io.StringIO(), io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="test",
        out=colour_out,
        err=colour_err,
    )
    assert colour_out.getvalue() == "\x1b[1m\x1b[36mtest\x1b[0m: \x1b[2mtoken\x1b[0m\n"
    assert colour_err.getvalue() == "\x1b[1m\x1b[36mtest\x1b[0m: \x1b[2mwarn\x1b[0m\n"


def test_no_color_strips_all_sgr_from_stream_and_activation_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """NO_COLOR removes every escape from streamed and activation lines."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.setenv("NO_COLOR", "1")
    activation.say("step", "say 'a' https://x.test")
    activation.notice("step", "notice")
    activation.warn("step", "warn")
    activation.error("step", "error")
    out, err = io.StringIO(), io.StringIO()
    argv = _python("import sys; print(\"see 'a' https://x.test\")")
    stream.run(argv, display=stream.Display.LIVE, label="test", out=out, err=err)
    captured = capsys.readouterr()
    assert captured.out == ("step: say 'a' https://x.test\nstep: [notice] notice\n")
    assert captured.err == "step: warning: warn\nstep: error: error\n"
    assert out.getvalue() == "test: see 'a' https://x.test\n"
    assert "\x1b" not in (out.getvalue() + err.getvalue() + captured.out + captured.err)


def test_protocol_forward_text_never_adds_sgr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forwarding captured protocol text stays byte-exact under forced colour."""
    monkeypatch.setenv("FORCE_COLOR", "1")
    sink = io.StringIO()
    text = "see 'quoted' at https://x.test\n"
    stream.forward_text(sink, text)
    assert sink.getvalue() == text
    assert "\x1b" not in sink.getvalue()


class _Terminal(io.StringIO):
    """A text buffer that reports itself as a terminal."""

    @override
    def isatty(self) -> bool:
        """Claim to be a terminal."""
        return True


def _clear_colour_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every colour variable the palette rules consult."""
    for name in ("CLICOLOR_FORCE", "FORCE_COLOR", "NO_COLOR", "TERM"):
        monkeypatch.delenv(name, raising=False)


def test_redirected_stderr_stays_plain_when_stdout_is_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A terminal stdout colours its lines while a redirected stderr gets no SGR."""
    _clear_colour_environment(monkeypatch)
    terminal = _Terminal()
    redirect = io.StringIO()
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(sys, "stderr", redirect)
    argv = _python(
        "import sys; sys.stdout.write('error: boom\\n'); sys.stdout.flush(); "
        "sys.stderr.write('warning: careful\\nordinary\\n'); sys.stderr.flush()"
    )
    stream.run(argv, display=stream.Display.LIVE, label="test")
    assert "\x1b[" in terminal.getvalue()
    errors = redirect.getvalue()
    assert errors == "test: warning: careful\ntest: ordinary\n"
    assert "\x1b[" not in errors


def test_redirected_stdout_stays_plain_when_stderr_is_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A terminal stderr colours its lines while a redirected stdout gets no SGR."""
    _clear_colour_environment(monkeypatch)
    redirect = io.StringIO()
    terminal = _Terminal()
    monkeypatch.setattr(sys, "stdout", redirect)
    monkeypatch.setattr(sys, "stderr", terminal)
    argv = _python(
        "import sys; sys.stdout.write('error: boom\\nordinary\\n'); "
        "sys.stdout.flush(); sys.stderr.write('warning: careful\\n'); "
        "sys.stderr.flush()"
    )
    stream.run(argv, display=stream.Display.LIVE, label="test")
    out_text = redirect.getvalue()
    assert out_text == "test: error: boom\ntest: ordinary\n"
    assert "\x1b[" not in out_text
    err_text = terminal.getvalue()
    assert err_text.startswith("\x1b[1m\x1b[36mtest\x1b[0m: ")
    assert "warning" in err_text
    assert "\x1b[" in err_text


def test_explicit_out_redirected_to_stderr_stays_plain_when_stdout_is_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit redirected out sink gets no SGR even when sys.stdout is a terminal."""
    _clear_colour_environment(monkeypatch)
    terminal = _Terminal()
    redirect = io.StringIO()
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(sys, "stderr", redirect)
    argv = _python(
        "import sys; sys.stdout.write('error: boom\\n'); sys.stdout.flush(); "
        "sys.stderr.write('warning: careful\\n'); sys.stderr.flush()"
    )
    stream.run(
        argv, display=stream.Display.LIVE, label="test", out=redirect, err=redirect
    )
    text = redirect.getvalue()
    assert "error: boom" in text
    assert "warning: careful" in text
    assert "\x1b[" not in text
    assert terminal.getvalue() == ""


def test_explicit_err_redirected_to_stdout_stays_plain_when_stderr_is_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit redirected err sink gets no SGR even when sys.stderr is a terminal."""
    _clear_colour_environment(monkeypatch)
    redirect = io.StringIO()
    terminal = _Terminal()
    monkeypatch.setattr(sys, "stdout", redirect)
    monkeypatch.setattr(sys, "stderr", terminal)
    argv = _python(
        "import sys; sys.stdout.write('error: boom\\n'); sys.stdout.flush(); "
        "sys.stderr.write('warning: careful\\n'); sys.stderr.flush()"
    )
    stream.run(
        argv, display=stream.Display.LIVE, label="test", out=redirect, err=redirect
    )
    text = redirect.getvalue()
    assert "error: boom" in text
    assert "warning: careful" in text
    assert "\x1b[" not in text
    assert terminal.getvalue() == ""


class _BlockingTail:
    """A tail recorder that blocks the first recorded line until released."""

    def __init__(self) -> None:
        """Start with the reached and release gates closed."""
        self.reached = threading.Event()
        self.release = threading.Event()

    def add(self, _line: str) -> None:
        """Signal that the emit passed the stopped check and wait to proceed."""
        self.reached.set()
        self.release.wait(timeout=5)

    def text(self) -> str:
        """Return an empty tail."""
        return ""


def test_stop_after_emit_check_drops_line_before_log_write() -> None:
    """A pump stopped after its first check still writes nothing to the log."""
    log = io.StringIO()
    blocking = _BlockingTail()
    # WHY: the pump only calls add and text on its tail, and a real deque cannot
    # pause the emit between its stopped check and the write lock.
    # WHY: the pump only reads through read1, which the test reader provides;
    # a real pipe would make the pause timing nondeterministic.
    reader = cast(io.BufferedReader, _ReleasingReader(threading.Event()))
    pump = stream._Pump(
        reader,
        sink=None,
        log_handle=log,
        report_handle=None,
        label="test",
        watcher=None,
        state=Activity(),
        raw=[],
        paint=output.Palette(stdout_enabled=False, stderr_enabled=False),
        tail=cast(stream._Tail, blocking),
    )
    thread = threading.Thread(target=lambda: pump._emit("late"), daemon=True)
    thread.start()
    try:
        assert blocking.reached.wait(timeout=5)
        pump.stop()
    finally:
        blocking.release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert log.getvalue() == ""


def test_finish_drains_trailing_lines_before_stopping_pumps(tmp_path: Path) -> None:
    """A child that exits before a grandchild closes its pipe still flushes trailing output."""
    grandchild = "import time; time.sleep(0.2); print('trailing', flush=True)"
    argv = _python(
        "import subprocess, sys; "
        f"subprocess.Popen((sys.executable, '-c', {grandchild!r})); sys.exit(1)"
    )
    out, err = io.StringIO(), io.StringIO()
    completed = stream.run(
        argv, display=stream.Display.LIVE, label="test", out=out, err=err
    )
    assert completed.returncode == 1
    assert "test: trailing\n" in out.getvalue()
    log_path = tmp_path / "hidden.log"
    hidden_err = io.StringIO()
    stream.run(
        argv,
        display=stream.Display.LIVE,
        label="apply",
        report=stream.Report(frozenset(), log_path),
        out=io.StringIO(),
        err=hidden_err,
    )
    assert "apply: trailing" in hidden_err.getvalue()
    assert "apply: trailing\n" in log_path.read_text(encoding="utf-8")


def test_core_git_tree_repo_symlink_skills_and_rv_probes_stream_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every core probe and git wait selects LIVE with its stable module label."""
    checkout = tmp_path / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "src" / "flake.nix").write_text("{}\n", encoding="utf-8")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []

    def fake_run(argv: Sequence[str], **options: object) -> process.Completed:
        """Record one probe and answer with its expected content."""
        command = tuple(argv)
        calls.append((command, options))
        if "--show-toplevel" in command:
            stdout = f"{checkout}\n"
        elif "--is-inside-work-tree" in command:
            stdout = "true\n"
        else:
            stdout = "probe-out\n"
        return process.Completed(
            argv=command, returncode=0, stdout=stdout, stderr="probe-err\n"
        )

    monkeypatch.setattr(stream, "run", fake_run)
    monkeypatch.setattr(repo.shutil, "which", lambda _name: "git")
    monkeypatch.setattr(symlinks.sys, "platform", "darwin")
    link = tmp_path / "link"
    link.write_text("fixture\n", encoding="utf-8")

    result = dev_repos.run_git("git", ("status",), env={"PATH": "/bin"})
    assert result.ok is True
    assert repo._git_root() == checkout
    assert tree.Tree(checkout, {"PATH": "/bin"}, 7.0)._in_work_tree() is True
    symlinks.protect_symlink("test", link)
    assert skills._clawhub_install("alpha", tmp_path / "work").returncode == 0
    assert rv_packages._run(("rv", "sync")) == 0

    assert [command[0] for command, _options in calls] == [
        "git",
        "git",
        "git",
        "/usr/bin/chflags",
        "clawhub",
        "rv",
    ]
    labels = [
        "dev-repos",
        "repo",
        "tree",
        "symlinks",
        "clawhub-skills",
        "rv-packages",
    ]
    for (_command, options), label in zip(calls, labels, strict=True):
        assert options["display"] is stream.Display.LIVE
        assert options["label"] == label
        assert options["check"] is False
        assert "reason" not in options
    for index in (1, 2):
        assert calls[index][1]["out"] is sys.stderr
        assert calls[index][1]["err"] is sys.stderr
    tree_options = calls[2][1]
    assert tree_options["cwd"] == checkout
    assert tree_options["timeout"] == 7.0


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_an_interrupt_is_not_forwarded_to_a_child_the_terminal_already_signalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An interrupted child in this process's group is never sent a second interrupt."""
    signals: list[tuple[int, int]] = []
    deliver = process.signal_tree

    def spy(child: subprocess.Popen[bytes], number: int, *, label: str) -> None:
        """Record the target the ender proved and deliver the signal."""
        signals.append((child.pid, number))
        deliver(child, number, label=label)

    real_sleep = time.sleep
    raised: list[bool] = []

    def interrupt(seconds: float) -> None:
        """Raise the operator's interrupt on the first poll, then let the run sleep."""
        if raised:
            real_sleep(seconds)
            return
        raised.append(True)
        raise KeyboardInterrupt

    monkeypatch.setattr(process, "signal_tree", spy)
    monkeypatch.setattr(stream.time, "sleep", interrupt)
    started = time.monotonic()

    with pytest.raises(KeyboardInterrupt):
        stream.run(
            _python("import time; time.sleep(60)"),
            display=stream.Display.LIVE,
            label="test",
            out=io.StringIO(),
            err=io.StringIO(),
        )

    assert signals == []
    assert time.monotonic() - started < 10


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_an_interrupt_reaches_a_grouped_child_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An interrupted child that leads its own group is forwarded one interrupt and collected."""
    signals: list[tuple[int, int]] = []
    deliver = process.signal_tree

    def spy(child: subprocess.Popen[bytes], number: int, *, label: str) -> None:
        """Record the target the ender proved and deliver the signal."""
        signals.append((child.pid, number))
        deliver(child, number, label=label)

    out = io.StringIO()
    raised: list[bool] = []

    def interrupt(seconds: float) -> None:
        """Wait for the child's readiness line, then raise the interrupt once."""
        if raised:
            _REAL_SLEEP(seconds)
            return
        deadline = time.monotonic() + 10
        while "CHILD READY" not in out.getvalue() and time.monotonic() < deadline:
            _REAL_SLEEP(0.02)
        raised.append(True)
        raise KeyboardInterrupt

    monkeypatch.setattr(process, "signal_tree", spy)
    monkeypatch.setattr(stream.time, "sleep", interrupt)

    with pytest.raises(KeyboardInterrupt):
        stream.run(
            _python(
                "import signal, sys, time\n"
                "signal.signal(signal.SIGINT, lambda *_args: sys.exit(130))\n"
                "print('CHILD READY', flush=True)\n"
                "time.sleep(60)\n"
            ),
            display=stream.Display.LIVE,
            label="test",
            # WHY a timeout: it is what puts the child in a group of its own,
            # which is the only case the terminal no longer signals.
            timeout=60.0,
            out=out,
            err=io.StringIO(),
        )

    assert len(signals) == 1
    pid, number = signals[0]
    assert number == signal.SIGINT
    assert not _alive(pid)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_a_signalled_child_reaches_the_log_with_what_it_prints_on_the_way_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child's shutdown line reaches the console sink and the run-log writer."""
    log_path = tmp_path / "apply.log"
    out = io.StringIO()
    err = io.StringIO()
    argv = _python(
        "import signal, sys, time\n"
        "def stop(*_args):\n"
        "    print('CHILD SHUTTING DOWN', flush=True)\n"
        "    sys.exit(130)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "print('CHILD READY', flush=True)\n"
        "time.sleep(60)\n"
    )
    real_sleep = time.sleep
    raised: list[bool] = []

    def interrupt(seconds: float) -> None:
        """Wait for the child's readiness line, then raise the interrupt once."""
        if raised:
            real_sleep(seconds)
            return
        deadline = time.monotonic() + 10
        while "CHILD READY" not in out.getvalue() and time.monotonic() < deadline:
            real_sleep(0.02)
        raised.append(True)
        raise KeyboardInterrupt

    monkeypatch.setattr(stream.time, "sleep", interrupt)

    with pytest.raises(KeyboardInterrupt):
        stream.run(
            argv,
            display=stream.Display.LIVE,
            label="apply",
            report=stream.Report(frozenset({"preflight"}), log_path),
            log=log_path,
            stage="preflight",
            out=out,
            err=err,
        )

    # WHY both destinations: the pumps keep draining until the child is collected
    # and its readers hit EOF, so the SIGTERM handler's line is forwarded like any
    # other rather than dropped once the run starts ending.
    assert "apply: CHILD SHUTTING DOWN\n" in out.getvalue()
    assert "apply: CHILD SHUTTING DOWN\n" in log_path.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX only")
def test_a_child_that_can_be_ended_leads_its_own_group_before_the_signal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child a timeout may end is proven to lead its own group before the tree ender runs."""
    proofs: list[bool] = []
    labels: list[str] = []

    def end(child: subprocess.Popen[bytes], *, label: str, grace: float) -> None:
        """Record the group proof and the label the ender needs, then end the child."""
        del grace
        labels.append(label)
        proofs.append(
            os.getpgid(child.pid) == child.pid  # ty: ignore[possibly-missing-attribute] - POSIX-only API
        )
        child.kill()

    monkeypatch.setattr(process, "end_tree", end)

    with pytest.raises(TimeoutError):
        stream.run(
            _python("import time; time.sleep(60)"),
            display=stream.Display.LIVE,
            label="test",
            timeout=0.2,
            out=io.StringIO(),
            err=io.StringIO(),
        )

    assert proofs == [True]
    assert labels == ["test"]


@pytest.mark.skipif(
    sys.platform == "win32", reason="PTYs and job control are POSIX only"
)
def test_a_terminal_interrupt_reports_once_and_keeps_the_foreground_group() -> None:
    """A real terminal interrupt ends the child and leaves the run in the foreground group."""
    script = (
        "import os, sys\n"
        "from nucleus.core import stream\n"
        f"quiet = {_QUIET_INTERRUPT_CHILD!r}\n"
        "try:\n"
        "    stream.run(\n"
        "        (sys.executable, '-c', quiet),\n"
        "        display=stream.Display.LIVE,\n"
        "        label='apply',\n"
        "        stdio=stream.Stdio.INHERIT,\n"
        "    )\n"
        "finally:\n"
        "    print(f'FOREGROUND {int(os.tcgetpgrp(0) == os.getpgid(0))}', flush=True)\n"
    )

    # WHY the interrupt byte: the terminal sends SIGINT to the foreground process
    # group, which is what the operator's Ctrl-C does; the foreground report then
    # proves the run never took that group away from the process handling it.
    status, text = _run_in_pty(script, feed=b"\x03", feed_at=1.0)

    assert "FOREGROUND 1" in text
    assert text.count("Traceback (most recent call last)") == 1
    children = [
        line
        for line in text.splitlines()
        if line.startswith("CHILD ") and line[6:].isdigit()
    ]
    assert len(children) == 1
    assert not _alive(int(children[0].split()[1]))
    # WHY these two: CPython re-raises an unhandled KeyboardInterrupt with the
    # default handler once it has printed the traceback, so the same death is
    # status 1 on some builds and the SIGINT death a shell reports as 130 on
    # others, while a script the run failed to end is killed by the deadline.
    assert status in (1, -signal.SIGINT)

"""Pin the terminal-state guard: attributes, autowrap, cursor, and no terminal."""

import importlib
import io
import os
import select
import signal
import subprocess
import sys
import time
import traceback
import types
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core import terminal_state

"""Public API of this test module (empty: no symbols are exported)."""
__all__: tuple[str, ...] = ()

"""The escape that turns autowrap (DECAWM) back on."""
_AUTOWRAP_ON = b"\x1b[?7h"

"""The escape that turns autowrap off, as a child that breaks the terminal writes."""
_AUTOWRAP_OFF = b"\x1b[?7l"

"""The escape that shows the cursor again."""
_CURSOR_VISIBLE = b"\x1b[?25h"

"""The escape that hides the cursor, as a child that breaks the terminal writes."""
_CURSOR_HIDDEN = b"\x1b[?25l"

"""The repair escapes the guard writes, which must never reach ``sys.stdout``.

WHY the exact sequences and not the bare escape character: the forked child's
``sys.stdout`` also carries ``post_activation``'s own console lines, and
``output.palette_for`` forces colour on both streams whenever ``FORCE_COLOR`` or
``CLICOLOR_FORCE`` is set, so a painted label would be mistaken for a leak.
"""
_REPAIRS = (_AUTOWRAP_ON, _CURSOR_VISIBLE)

"""The environment variable naming the file a forked child reports its findings in."""
_REPORT_ENV = "TERMINAL_STATE_REPORT"

"""The environment variable naming the source directory of the probe package."""
_PROBE_SOURCE_ENV = "TERMINAL_STATE_PROBE_SOURCE"

"""The environment variable naming how many failing jobs the runner child declares."""
_JOB_COUNT_ENV = "TERMINAL_STATE_JOB_COUNT"

"""The package name the terminal-breaking probe job answers to."""
_PROBE_PACKAGE = "terminal_state_probe"

"""The environment variable naming the file an interrupted job marks its change in."""
_JOB_READY_ENV = "TERMINAL_STATE_JOB_READY"

"""The environment variable naming the file the interrupted runner reports its outcome in."""
_OUTCOME_ENV = "TERMINAL_STATE_OUTCOME"

"""The outcome a real interrupt ends the run with, never a plain return or the failure path."""
_INTERRUPTED = ("KeyboardInterrupt",)

"""The repository's ``src`` directory, so a child process imports the package under test."""
_REPO_SRC = str(Path(__file__).resolve().parents[4] / "src")

"""The whole budget, in seconds, for draining one pseudo-terminal and its child.

Every wait below is bounded by this one deadline, so a child that never writes
and never exits fails its test instead of hanging the suite.
"""
_DEADLINE = 5.0

"""One readiness wait, in seconds, so the drain loop notices the deadline."""
_SLICE = 0.05

"""The byte count one non-blocking read asks a pseudo-terminal master for."""
_READ_SIZE = 4096

"""The status a forked child reports when its own script raised."""
_CHILD_FAILED = 70

"""The status a forked child reports when a repair escape reached its ``sys.stdout``."""
_LEAKED = 71

"""The skip marker for the tests that need the POSIX pseudo-terminal API."""
_pty_required = pytest.mark.skipif(
    sys.platform == "win32",
    reason="stdio pty and POSIX terminal attributes are unavailable on Windows",
)

"""The forked child that leaves the terminal in raw mode inside the guard.

It reports whether its own change took effect and whether the guard undid it, so
the assertions never depend on the attributes the pseudo-terminal starts with.
"""
_RAW_CHILD = """
import os
import pathlib
import termios

from nucleus.core import terminal_state

saved = termios.tcgetattr(0)
flags = termios.ECHO | termios.ICANON
with terminal_state.guard():
    broken = termios.tcgetattr(0)
    broken[3] ^= flags
    termios.tcsetattr(0, termios.TCSANOW, broken)
    changed = (termios.tcgetattr(0)[3] & flags) != (saved[3] & flags)
# WHY the mask: the pseudo-terminal driver sets PENDIN itself after a raw spell,
# so only the bits the child flipped decide whether the guard restored it.
restored = (termios.tcgetattr(0)[3] & flags) == (saved[3] & flags)
pathlib.Path(os.environ["TERMINAL_STATE_REPORT"]).write_text(
    f"changed={changed}\\nrestored={restored}\\n", encoding="utf-8"
)
"""

"""The forked child that turns autowrap and the cursor off inside the guard.

The escapes go to the child's terminal device exactly as a job would write them,
so the assertions read the two machine modes off the device itself.
"""
_MODES_CHILD = """
import os

from nucleus.core import terminal_state

descriptor = os.open("/dev/tty", os.O_WRONLY)
try:
    with terminal_state.guard():
        os.write(descriptor, b"\\x1b[?7l\\x1b[?25l")
finally:
    os.close(descriptor)
"""

"""The forked child that redirects its standard input away from its own terminal.

The two machine modes need only the controlling terminal, so the guard must still
repair them although it can no longer snapshot the attributes.
"""
_REDIRECTED_STDIN_CHILD = """
import os

from nucleus.core import terminal_state

descriptor = os.open("/dev/tty", os.O_WRONLY)
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.close(null)
try:
    with terminal_state.guard():
        os.write(descriptor, b"\\x1b[?7l\\x1b[?25l")
finally:
    os.close(descriptor)
"""

"""The child that runs the guard with no controlling terminal attached.

It counts the bytes the repair half would write to a terminal, so the assertions
pin that neither capability reaches a device the child does not have.
"""
_NO_TERMINAL_CHILD = """
import os
import sys

from nucleus.core import terminal_state


class Writer:
    def __init__(self, module):
        self.module = module
        self.writes = []

    def __getattr__(self, name):
        return getattr(self.module, name)

    def write(self, descriptor, data):
        self.writes.append(data)
        return self.module.write(descriptor, data)


try:
    descriptor = os.open("/dev/tty", os.O_WRONLY)
except OSError:
    pass
else:
    os.close(descriptor)
    sys.exit("the child kept a controlling terminal, so it cannot show this case")
writer = Writer(os)
terminal_state.os = writer
with terminal_state.guard():
    print("guard: entered")
print("guard: left")
print(f"terminal writes: {len(writer.writes)}")
"""

"""The descriptor that names the terminal a forked child owns."""
_STDIN = 0

"""The job the interrupt test runs: it breaks its terminal, marks it, then sleeps.

The sleep outlives the whole test budget, so the run is only ever ended by the
interrupt and never by the job finishing on its own.
"""
_SLEEPING_JOB_MODULE = """
import os
import pathlib
import termios
import time

descriptor = os.open("/dev/tty", os.O_RDWR)
attributes = termios.tcgetattr(descriptor)
attributes[1] &= ~termios.OPOST
attributes[3] &= ~(termios.ECHO | termios.ICANON)
termios.tcsetattr(descriptor, termios.TCSANOW, attributes)
os.write(descriptor, b"\\x1b[?7l\\x1b[?25l")
os.close(descriptor)
# WHY a rename: the test interrupts once the marker exists, so a plain write
# would let it read the file before the pid landed in it; ``os.replace`` makes
# the marker appear complete the moment it appears at all.
ready = pathlib.Path(os.environ["TERMINAL_STATE_JOB_READY"])
staging = ready.with_name(ready.name + ".partial")
staging.write_text(str(os.getpid()), encoding="utf-8")
os.replace(staging, ready)
time.sleep(300)
"""

"""The forked child that runs the sleeping job list through the real runner."""
_INTERRUPTED_RUN_CHILD = """
import fcntl
import os
import pathlib
import termios

from nucleus.core import post_activation

os.setsid()
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
outcome = "returned"
try:
    post_activation.run(
        (post_activation.Job(name="sleeper", module="job"),),
        package="terminal_state_probe",
    )
except BaseException as error:
    outcome = type(error).__name__
pathlib.Path(os.environ["TERMINAL_STATE_OUTCOME"]).write_text(outcome, encoding="utf-8")
# WHY the status: an interrupt that reached the run leaves this child with the
# shell's SIGINT status, while the ordinary failure path raises and exits zero,
# so the test can tell a delivered interrupt from a swallowed one.
raise SystemExit(130 if outcome == "KeyboardInterrupt" else 0)
"""

"""The job the probe package runs: it breaks the terminal, then exits non-zero."""
_PROBE_MODULE = """
import os
import termios

descriptor = os.open("/dev/tty", os.O_RDWR)
attributes = termios.tcgetattr(descriptor)
attributes[3] ^= termios.ECHO | termios.ICANON
termios.tcsetattr(descriptor, termios.TCSANOW, attributes)
os.write(descriptor, b"\\x1b[?7l\\x1b[?25l")
os.close(descriptor)
raise SystemExit(3)
"""

"""The forked child that runs failing jobs through the post-activation runner.

It registers the on-disk probe package the way an installed package is
registered, runs as many jobs as the environment names so one guard covers the
whole list, then reports whether the runner raised and whether the terminal
attributes it captured before the run came back afterwards.
"""
_FAILING_JOB_CHILD = """
import os
import pathlib
import sys
import termios
import types

from nucleus.core import post_activation

source = pathlib.Path(os.environ["TERMINAL_STATE_PROBE_SOURCE"])
module = types.ModuleType("terminal_state_probe")
module.__file__ = str(source / "terminal_state_probe" / "__init__.py")
sys.modules["terminal_state_probe"] = module
inherited = os.environ.get("PYTHONPATH")
os.environ["PYTHONPATH"] = (
    str(source) if not inherited else f"{source}{os.pathsep}{inherited}"
)
jobs = tuple(
    post_activation.Job(name=f"breaker{index}", module="job")
    for index in range(int(os.environ["TERMINAL_STATE_JOB_COUNT"]))
)
saved = termios.tcgetattr(0)
flags = termios.ECHO | termios.ICANON
failed = False
try:
    post_activation.run(jobs, package="terminal_state_probe")
except post_activation.PostActivationError:
    failed = True
# WHY the mask: the pseudo-terminal driver sets PENDIN itself after a raw spell,
# so only the bits the job flipped decide whether the guard restored them.
restored = (termios.tcgetattr(0)[3] & flags) == (saved[3] & flags)
pathlib.Path(os.environ["TERMINAL_STATE_REPORT"]).write_text(
    f"failed={failed}\\nrestored={restored}\\n", encoding="utf-8"
)
"""


def _environment() -> dict[str, str]:
    """Return the environment that lets a fresh interpreter import this repository."""
    inherited = os.environ.get("PYTHONPATH")
    entries = [_REPO_SRC]
    if inherited is not None and inherited != "":
        entries.append(inherited)
    return {**os.environ, "PYTHONPATH": os.pathsep.join(entries)}


def _fork() -> tuple[int, int]:
    """Return a forked child's pid and the master descriptor of its pseudo-terminal."""
    pty = importlib.import_module("pty")
    # WHY the member check: the pseudo-terminal module exists only on POSIX, and a
    # type checker that reads every platform sees its members as possibly missing.
    if not hasattr(pty, "fork"):
        raise RuntimeError("this host has no pseudo-terminal to fork")
    return pty.fork()


def _drain(master: int, *, deadline: float) -> bytes:
    """Return everything the pseudo-terminal master received before ``deadline``.

    The master is non-blocking and every wait is capped by the remaining budget,
    so a child that never writes cannot stall this loop.
    """
    os.set_blocking(master, False)
    chunks: list[bytes] = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ready, _, _ = select.select([master], [], [], min(_SLICE, remaining))
        if not ready:
            continue
        try:
            chunk = os.read(master, _READ_SIZE)
        except BlockingIOError:
            continue
        except OSError:
            # WHY: both operating systems signal a closed slave through the master,
            # macOS with EIO and Linux with EIO or a zero-length read.
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _reap(pid: int, *, deadline: float) -> int:
    """Return the child's exit status, ending it if it outlives ``deadline``."""
    # WHY the member checks: ``WNOHANG`` and ``waitstatus_to_exitcode`` exist only
    # on POSIX, which is the only place this module's pseudo-terminal code runs.
    if not hasattr(os, "WNOHANG") or not hasattr(os, "waitstatus_to_exitcode"):
        raise RuntimeError("this host cannot collect a forked child")
    while True:
        finished, status = os.waitpid(pid, os.WNOHANG)
        if finished != 0:
            return os.waitstatus_to_exitcode(status)
        if time.monotonic() >= deadline:
            # WHY the lookup: `signal` omits SIGKILL on Windows, where this module's
            # pseudo-terminal code never runs, so the member is resolved by name.
            os.kill(pid, signal.Signals["SIGKILL"])
            _, killed = os.waitpid(pid, 0)
            return os.waitstatus_to_exitcode(killed)
        time.sleep(_SLICE)


def _child_status(script: str) -> int:
    """Run ``script`` in this forked child and return the status it exits with."""
    # WHY: pytest replaces ``sys.stdin`` with a reader that is never a terminal,
    # while ``forkpty`` made this child's descriptor 0 the pseudo-terminal, so the
    # child hands the guard the terminal it really forked with.
    sys.stdin = os.fdopen(_STDIN, "r", encoding="utf-8", closefd=False)
    # WHY a string buffer for ``sys.stdout``: ``forkpty`` points it at this child's
    # own terminal, so a repair that wrote there instead of to the device would
    # still reach the master and pass every other assertion, while feeding escape
    # bytes into the log the apply tees ``sys.stdout`` into.
    stray = io.StringIO()
    sys.stdout = stray
    try:
        exec(  # noqa: S102 -- WHY: the probe script is this module's own source.
            compile(script, "<terminal-state-child>", "exec"), {"__name__": "child"}
        )
    except BaseException:  # noqa: BLE001 -- reported through the child's status
        traceback.print_exc()
        return _CHILD_FAILED
    finally:
        sys.stdout = sys.__stdout__
    written = stray.getvalue()
    if any(repair.decode("ascii") in written for repair in _REPAIRS):
        print(f"the guard wrote {written!r} to sys.stdout", file=sys.stderr)
        return _LEAKED
    return 0


def _run_in_terminal(script: str) -> tuple[int, bytes]:
    """Run ``script`` in a forked child that owns a new pseudo-terminal.

    The child is a session leader with the pseudo-terminal as its controlling
    terminal, so ``/dev/tty`` and descriptor 0 name the same real device the
    parent reads on the master side. The device is drained and the child is
    reaped afterwards, both inside one deadline, so neither step can block.
    """
    pid, master = _fork()
    if pid == 0:
        os._exit(_child_status(script))
    deadline = time.monotonic() + _DEADLINE
    try:
        output = _drain(master, deadline=deadline)
        status = _reap(pid, deadline=deadline)
    finally:
        os.close(master)
    return status, output


def _probe_source(tmp_path: Path, body: str = _PROBE_MODULE) -> Path:
    """Write the probe package whose one job is ``body`` and return its source root."""
    source = tmp_path / "probe-src"
    package = source / _PROBE_PACKAGE
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text(body, encoding="utf-8")
    return source


def _termios() -> types.ModuleType:
    """Return this host's ``termios`` module, which Windows does not bind."""
    return importlib.import_module("termios")


def _pump(master: int, *, until: Callable[[bytes], bool], deadline: float) -> bytes:
    """Return the pseudo-terminal output read until ``until`` holds or ``deadline`` passes.

    The master is non-blocking and every wait is capped by the remaining budget, so
    a child that writes nothing and exits nothing cannot stall this loop.
    """
    os.set_blocking(master, False)
    seen = bytearray()
    while not until(bytes(seen)) and time.monotonic() < deadline:
        ready, _, _ = select.select([master], [], [], _SLICE)
        if not ready:
            continue
        try:
            chunk = os.read(master, _READ_SIZE)
        except BlockingIOError:
            continue
        except OSError:
            # WHY: both operating systems signal a closed slave through the master.
            break
        if not chunk:
            break
        seen.extend(chunk)
    return bytes(seen)


def _gone(pid: int, *, deadline: float) -> bool:
    """Return whether ``pid`` stops naming a live process before ``deadline``."""
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(_SLICE)
    return False


def _findings(path: Path) -> list[str]:
    """Return the ``name=value`` findings the forked child wrote to ``path``."""
    return path.read_text(encoding="utf-8").splitlines()


@_pty_required
def test_attributes_a_child_left_changed_are_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child that leaves the terminal in raw mode has its change undone on exit."""
    report = tmp_path / "report.txt"
    monkeypatch.setenv(_REPORT_ENV, str(report))
    status, output = _run_in_terminal(_RAW_CHILD)
    assert status == 0, output
    assert _findings(report) == ["changed=True", "restored=True"]


@_pty_required
def test_autowrap_and_the_cursor_are_turned_back_on() -> None:
    """The escapes that undo a disabled autowrap and a hidden cursor reach the device."""
    status, output = _run_in_terminal(_MODES_CHILD)
    assert status == 0, output
    assert _AUTOWRAP_OFF in output
    assert _CURSOR_HIDDEN in output
    assert output.rindex(_AUTOWRAP_ON) > output.index(_AUTOWRAP_OFF)
    assert output.rindex(_CURSOR_VISIBLE) > output.index(_CURSOR_HIDDEN)


@_pty_required
def test_the_modes_are_repaired_without_a_terminal_on_standard_input() -> None:
    """A redirected standard input still leaves the two machine modes repaired."""
    status, output = _run_in_terminal(_REDIRECTED_STDIN_CHILD)
    assert status == 0, output
    assert _AUTOWRAP_OFF in output
    assert _CURSOR_HIDDEN in output
    assert output.rindex(_AUTOWRAP_ON) > output.index(_AUTOWRAP_OFF)
    assert output.rindex(_CURSOR_VISIBLE) > output.index(_CURSOR_HIDDEN)


def test_the_guard_does_nothing_without_a_terminal() -> None:
    """A run with no terminal neither reads attributes, writes an escape, nor fails."""
    completed = subprocess.run(
        (sys.executable, "-c", _NO_TERMINAL_CHILD),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        env=_environment(),
        start_new_session=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == [
        "guard: entered",
        "guard: left",
        "terminal writes: 0",
    ]


def test_the_guard_does_nothing_where_termios_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A host like Windows, which binds no ``termios``, neither reads nor fails."""
    # WHY both patches: Windows has neither the module nor the platform that
    # gives the name a value, and reaching the name at all raises ``NameError``.
    monkeypatch.setattr(terminal_state.sys, "platform", "win32")
    monkeypatch.delattr(terminal_state, "termios", raising=False)
    with terminal_state.guard():
        pass


@_pty_required
def test_a_failed_job_leaves_the_terminal_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that breaks the terminal and exits non-zero still leaves it repaired."""
    report = tmp_path / "report.txt"
    monkeypatch.setenv(_REPORT_ENV, str(report))
    monkeypatch.setenv(_PROBE_SOURCE_ENV, str(_probe_source(tmp_path)))
    monkeypatch.setenv(_JOB_COUNT_ENV, "1")
    status, output = _run_in_terminal(_FAILING_JOB_CHILD)
    assert status == 0, output
    assert _findings(report) == ["failed=True", "restored=True"]
    assert output.rindex(_AUTOWRAP_ON) > output.index(_AUTOWRAP_OFF)


@_pty_required
def test_a_real_interrupt_leaves_the_terminal_repaired_and_the_job_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A SIGINT that really interrupts the run repairs the terminal and ends the job."""
    ready = tmp_path / "job-ready"
    outcome = tmp_path / "outcome"
    monkeypatch.setenv(_JOB_READY_ENV, str(ready))
    monkeypatch.setenv(_OUTCOME_ENV, str(outcome))
    source = _probe_source(tmp_path, _SLEEPING_JOB_MODULE)
    env = _environment()
    env["PYTHONPATH"] = os.pathsep.join((str(source), env["PYTHONPATH"]))
    termios = _termios()
    pty = importlib.import_module("pty")
    # WHY the member check: the pseudo-terminal module exists only on POSIX, and a
    # type checker that reads every platform sees its members as possibly missing.
    if not hasattr(pty, "openpty"):
        raise RuntimeError("this host has no pseudo-terminal to open")
    # WHY the slave stays open in this process: its attributes are read here, by
    # the test, so the repair is asserted on the device and not on the word of the
    # child that performed it.
    master, slave = pty.openpty()
    baseline = termios.tcgetattr(slave)
    process = subprocess.Popen(
        (sys.executable, "-c", _INTERRUPTED_RUN_CHILD),
        cwd=tmp_path,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    seen = bytearray()
    deadline = time.monotonic() + _DEADLINE
    try:
        seen.extend(_pump(master, until=lambda text: ready.exists(), deadline=deadline))
        # WHY the interrupt waits for the marker: it must land while the job holds
        # the terminal broken, so the run is only interrupted once that is true.
        assert ready.exists(), bytes(seen)
        # WHY the master reads the terminal here: the slave descriptor stops naming
        # the device once the interrupted session leader exits, while the master
        # keeps reporting the same line settings.
        assert termios.tcgetattr(master) != baseline, bytes(seen)
        # WHY the negative pid: the runner made itself a session leader, so
        # ``-pid`` names its whole group and ``os.kill`` needs no member that
        # Windows lacks.
        os.kill(-process.pid, signal.SIGINT)
        # WHY the drain runs while the runner is still alive: the one failure line
        # and the job's traceback both go to this fake terminal, and a runner whose
        # writes fill the buffer cannot reach its own exit to be collected.
        seen.extend(
            _pump(
                master,
                until=lambda _text: process.poll() is not None,
                deadline=deadline,
            )
        )
        assert process.poll() is not None, bytes(seen)
        # WHY the bytes already collected: the repair escape normally arrives
        # during the pump above, so a condition that saw only what this pump
        # reads would sit here until the whole deadline passed.
        earlier = bytes(seen)
        seen.extend(
            _pump(
                master,
                until=lambda text: _AUTOWRAP_ON in earlier + text,
                deadline=deadline,
            )
        )
        job = int(ready.read_text(encoding="utf-8"))
        restored = termios.tcgetattr(master)
    finally:
        if process.poll() is None:
            # WHY the whole group: the runner made itself a session leader over
            # the job it started, so killing only the runner on this failure path
            # would leave that job to its 300-second sleep, with nobody left to
            # reap it or repair the terminal it broke.
            try:
                os.kill(-process.pid, signal.Signals["SIGKILL"])
            except ProcessLookupError:
                pass
            process.kill()
            process.wait()
        os.close(slave)
        os.close(master)
    assert outcome.exists(), bytes(seen)
    assert outcome.read_text(encoding="utf-8").strip() in _INTERRUPTED
    # WHY the status: a run that turned the interrupt into its ordinary failure
    # path exits zero, so only the interrupted status proves it reached the run.
    assert process.returncode == 130
    # WHY after the runner exited: the runner is the job's parent, so the job is
    # gone only once the runner has ended it and collected it.
    assert _gone(job, deadline=time.monotonic() + _DEADLINE)
    assert restored == baseline
    assert _AUTOWRAP_OFF in seen
    assert seen.rindex(_AUTOWRAP_ON) > seen.index(_AUTOWRAP_OFF)


@_pty_required
def test_one_guard_covers_every_job_of_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two failing jobs are repaired once, at the end, instead of once per job."""
    report = tmp_path / "report.txt"
    monkeypatch.setenv(_REPORT_ENV, str(report))
    monkeypatch.setenv(_PROBE_SOURCE_ENV, str(_probe_source(tmp_path)))
    monkeypatch.setenv(_JOB_COUNT_ENV, "2")
    status, output = _run_in_terminal(_FAILING_JOB_CHILD)
    assert status == 0, output
    assert _findings(report) == ["failed=True", "restored=True"]
    assert output.count(_AUTOWRAP_OFF) == 2
    assert output.count(_AUTOWRAP_ON) == 1

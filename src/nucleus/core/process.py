"""Process result records, executable names, and whole-tree child termination."""

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import override

from nucleus.core import output

"""Public API of this module."""
__all__ = (
    "CommandFailed",
    "Completed",
    "end_tree",
    "executable",
    "leads_group",
    "signal_tree",
)

"""The Windows tool that ends a process and every process it started."""
_TASKKILL = "taskkill"


@dataclass(frozen=True, slots=True)
class Completed:
    """A finished child process and its separately captured streams."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        """Return whether the child exited with status zero."""
        return self.returncode == 0


@dataclass(frozen=True, slots=True)
class CommandFailed(Exception):
    """A child process that exited non-zero while ``check`` was enabled."""

    completed: Completed

    def __post_init__(self) -> None:
        """Put the message in ``args``.

        The generated dataclass init skips ``Exception.__init__``, so the base
        constructor argument stays ``completed`` until this runs.
        """
        super().__init__(self.__str__())

    @override
    def __reduce__(self) -> tuple[type[CommandFailed], tuple[Completed]]:
        """Reconstruct from ``completed``, since ``args`` holds only the message."""
        return (type(self), (self.completed,))

    @override
    def __str__(self) -> str:
        """Name the executed program and its exit status."""
        argv0 = self.completed.argv[0]
        return f"{argv0} exited with status {self.completed.returncode}"


def executable(name: str) -> str:
    """Return the program file ``name`` names on this host.

    WHY: a Windows tool file carries ``.exe``, and only ``CreateProcess``
    appends that extension to a bare name; an availability probe or a report
    that received the bare name would name a different file than the spawn.
    """
    return f"{name}.exe" if sys.platform == "win32" else name


def end_tree(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], *, label: str, grace: float
) -> None:
    """End ``child`` and the processes that share its group, waiting ``grace`` after TERM.

    WHY the group and not just the child: a stalled ``nix`` or ``pwsh``
    grandchild holds the captured pipes open and outlives the direct child, so
    ending only that child leaves the run waiting on it. WHY the Windows arm:
    Windows has no process group for a negative pid to signal, and
    ``taskkill /T`` walks the parent chain instead; it forces the end, so there
    is no graceful step to wait for. WHY no raise: the child has already
    outlived its deadline, so a signal that cannot be delivered must not
    replace the timeout verdict the caller reports; on POSIX a refused signal
    is reported under ``label`` instead.
    """
    if sys.platform == "win32":
        subprocess.run(
            (_TASKKILL, "/T", "/F", "/PID", str(child.pid)),
            capture_output=True,
            check=False,
        )
        return
    # WHY no descendant walk for a child that leads no group: that case signals
    # ``child.pid`` alone, so a grandchild of it survives this call -- the
    # accepted cost of grouping only the children a run may have to end (see
    # ``stream.run``), since a walk of the parent chain is neither portable nor
    # safe against a child that exits and is re-parented mid-walk.
    # WHY one proof for both signals: Darwin answers ESRCH from `getpgid` for a
    # child that is already a zombie, which a SIGTERM-killed child is, so the
    # group is proven while the child is still reachable and SIGKILL then uses
    # that same, already proven id.
    leads = _leads_group(child)
    if leads is None:
        return
    _signal_one(child, label=label, leads=leads, number=signal.SIGTERM)
    grace_deadline = time.monotonic() + grace
    while True:
        remaining = grace_deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            time.sleep(remaining)
        except KeyboardInterrupt:
            # WHY: a second operator interrupt during cleanup must not skip the
            # SIGKILL below or replace the first error the caller re-raises.
            continue
    # WHY the lookup: `signal` omits SIGKILL on Windows, where this path never
    # runs, so the member is resolved by name on POSIX only.
    _signal_one(child, label=label, leads=leads, number=signal.Signals["SIGKILL"])


def signal_tree(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], number: int, *, label: str
) -> None:
    """Deliver ``number`` to the group ``child`` leads, and to ``child`` alone otherwise.

    WHY the proof first: pids and process group ids share one namespace and a
    group outlives its leader, so ``-child.pid`` for a child that never called
    ``setpgid`` names whatever unrelated group happens to carry that number,
    which both misses the real child and signals a stranger. WHY the direct
    signal: a child that leads nothing still has to be ended, and its own pid is
    the one target that is provably its own.
    """
    leads = _leads_group(child)
    if leads is None:
        # WHY nothing: the child has been collected already, so its pid may
        # belong to another process by now and neither target is provably ours.
        return
    _signal_one(child, label=label, leads=leads, number=number)


def leads_group(
    child: subprocess.Popen[str] | subprocess.Popen[bytes],
) -> bool:
    """Return whether ``child`` is proven to lead its own process group.

    A child already collected leads nothing this run may signal, so it answers
    ``False`` rather than leaving the caller to interpret an unknown.
    """
    return _leads_group(child) is True


def _signal_one(
    child: subprocess.Popen[str] | subprocess.Popen[bytes],
    *,
    label: str,
    leads: bool,
    number: int,
) -> None:
    """Signal the proven target for ``child``: its group when it leads one, else itself."""
    if leads and _group_signal(child, number):
        return
    _direct_signal(child, label=label, number=number)


def _leads_group(
    child: subprocess.Popen[str] | subprocess.Popen[bytes],
) -> bool | None:
    """Return whether ``child`` leads its own group, or ``None`` once it is collected."""
    # WHY the recorded status instead of ``poll``: polling reaps an exited child,
    # which destroys the only proof of the group this run may still signal.
    if child.returncode is not None:
        return None
    # WHY ``False`` is normal and not a defect: a supervised child may
    # legitimately lead no group, because ``stream.run`` groups only the
    # children a run may have to end -- the ones that prompt on the inherited
    # terminal stay in the run's own group, since a new session would cost them
    # that controlling terminal, and a group of their own would lose it to
    # SIGTTIN and SIGTTOU.
    # WHY the guard: ``getpgid`` is bound on POSIX only, and a Windows child has
    # no process group for a negative pid to name in the first place.
    if not hasattr(os, "getpgid"):
        return False
    try:
        return os.getpgid(child.pid) == child.pid
    except ProcessLookupError:
        return None


def _group_signal(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], number: int
) -> bool:
    """Signal the group ``child`` leads and say whether the signal reached it.

    WHY two attempts and WHY the reap: Darwin answers EPERM, not ESRCH, for a
    group signal whose leader is a zombie, which a SIGTERM-killed leader is;
    reaping it makes the group signal legal, which is what SIGKILL needs to
    reach the grandchildren behind it. WHY EPERM on the second attempt is not
    reported here: the caller falls back to the direct child, and only a signal
    that misses that too is a failure worth naming.
    """
    for _ in range(2):
        try:
            # WHY the negative pid: it is the portable spelling of `killpg`.
            os.kill(-child.pid, number)
        except ProcessLookupError:
            # WHY nothing: the group has no members left, so the tree is gone.
            return True
        except PermissionError:
            child.poll()
            continue
        else:
            return True
    return False


def _direct_signal(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], number: int, *, label: str
) -> None:
    """Signal ``child`` by its own pid and report under ``label`` a signal it cannot receive.

    WHY the report: the child is this process's own, so a refused signal means a
    process outlives the run, and the negative-pid bug stayed invisible because
    that outcome was silent. WHY a report instead of an exception: the caller's
    verdict still decides the run's status, so the report is one line and the
    caller's error is the one it raises.
    """
    if child.returncode is not None:
        # WHY nothing: a collected child needs no signal, and its pid may be
        # another live process's by now.
        return
    try:
        os.kill(child.pid, number)
    except ProcessLookupError:
        # WHY nothing: the process exited before the signal arrived, so there is
        # nothing left for it to reach.
        return
    except PermissionError:
        # WHY ``output.emit``: every other line in core carries the caller's
        # label and a level, and a nucleus-owned label is never prefixed with
        # ``nucleus:``.
        output.emit(
            label,
            f"could not signal process {child.pid} with signal {number}",
            level=output.Level.ERROR,
            palette=output.palette(),
            stdout=sys.stdout,
            stderr=sys.stderr,
        )

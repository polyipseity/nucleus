"""Process result records, executable names, and whole-tree child termination."""

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import override

"""Public API of this module."""
__all__ = ("CommandFailed", "Completed", "end_tree", "executable")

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
    child: subprocess.Popen[str] | subprocess.Popen[bytes], *, grace: float
) -> None:
    """End ``child`` and every process it started, waiting ``grace`` after TERM.

    WHY the whole tree: a stalled ``nix`` or ``pwsh`` grandchild holds the
    captured pipes open and outlives the direct child, so ending only that
    child leaves the run waiting on it. WHY the Windows arm: Windows has no
    process group for a negative pid to signal, and ``taskkill /T`` walks the
    parent chain instead; it forces the end, so there is no graceful step to
    wait for. WHY silent: the child has already outlived its deadline, so a
    signal that cannot be delivered must not replace the timeout verdict the
    caller reports.
    """
    if sys.platform == "win32":
        subprocess.run(
            (_TASKKILL, "/T", "/F", "/PID", str(child.pid)),
            capture_output=True,
            check=False,
        )
        return
    _signal_group(child, signal.SIGTERM)
    time.sleep(grace)
    # WHY the lookup: `signal` omits SIGKILL on Windows, where this path never
    # runs, so the member is resolved by name on POSIX only.
    _signal_group(child, signal.Signals["SIGKILL"])


def _signal_group(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], number: int
) -> None:
    """Signal the child's process group, reaping an exited leader first.

    WHY the poll: the child leads its own process group, and Darwin answers
    EPERM, not ESRCH, when a group signal targets a group whose leader is a
    zombie, which a SIGTERM-killed leader is. Reaping it makes the signal legal
    and lets SIGKILL still reach the grandchildren behind it.
    WHY two attempts and WHY silent: the child has already outlived its deadline,
    so a signal that cannot be delivered must not replace the timeout verdict;
    the step runner suppresses the same failures downstream.
    """
    for _ in range(2):
        child.poll()
        try:
            # WHY the negative pid: it is the portable spelling of `killpg`.
            os.kill(-child.pid, number)
        except ProcessLookupError:
            return
        except PermissionError:
            continue
        else:
            return

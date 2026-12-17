"""Subprocess execution from an argv sequence, never a shell string."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import override

"""Public API of this module."""
__all__ = ("CommandFailed", "Completed", "end_tree", "executable", "run")

"""How long a timed-out child gets to exit after SIGTERM before SIGKILL."""
_GRACE_SECONDS = 0.2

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


def run(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    input: str | None = None,
    timeout: float | None = None,
    check: bool = True,
    new_session: bool = False,
) -> Completed:
    """Run ``argv`` without a shell and return its captured result.

    Streams stay separate and are decoded as UTF-8 with replacement. A
    non-zero exit raises :class:`CommandFailed` when ``check`` is true, and a
    timeout raises :class:`TimeoutError` naming ``argv``. An empty ``argv``
    raises :class:`ValueError` before any child is spawned. ``new_session``
    keeps the child and everything it starts separable, so a timeout ends all
    of them rather than the direct child alone. ``input`` reaches the child on
    stdin, which a pipe-feeding child such as ``tee`` needs.
    """
    if not argv:
        raise ValueError("argv must not be empty")
    command = tuple(argv)
    process: subprocess.Popen[bytes] = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE if input is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=new_session,
    )
    try:
        stdout, stderr = process.communicate(
            input=None if input is None else input.encode(),
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        _stop(process, group=new_session)
        raise TimeoutError(f"timed out after {timeout}s: {command!r}") from exc
    completed = Completed(
        argv=command,
        returncode=process.returncode,
        stdout=stdout.decode("utf-8", errors="replace"),
        stderr=stderr.decode("utf-8", errors="replace"),
    )
    if check and not completed.ok:
        raise CommandFailed(completed)
    return completed


def end_tree(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], *, grace: float
) -> None:
    """End ``child`` and every process it started, waiting ``grace`` after TERM.

    WHY the whole tree: a stalled ``nix`` or ``pwsh`` grandchild holds the
    captured pipes open and outlives the direct child, so ending only that
    child leaves the run waiting on it. WHY the Windows arm: ``subprocess``
    ignores ``start_new_session`` there, so no process group exists to signal,
    and ``taskkill /T`` walks the parent chain instead; it forces the end, so
    there is no graceful step to wait for. WHY silent: the child has already
    outlived its deadline, so a signal that cannot be delivered must not
    replace the timeout verdict the caller reports.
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


def _stop(child: subprocess.Popen[bytes], *, group: bool) -> None:
    """End a timed-out child, and with ``group`` every process it started.

    WHY the graceful step: the shell runner sends TERM and then KILL after the
    same short grace (``nucleus.core.steps``), so a step that traps
    TERM gets the same chance to clean up.
    """
    if not group:
        child.kill()
        child.communicate()
        return
    end_tree(child, grace=_GRACE_SECONDS)
    child.communicate()


def _signal_group(
    child: subprocess.Popen[str] | subprocess.Popen[bytes], number: int
) -> None:
    """Signal the child's process group, reaping an exited leader first.

    WHY the poll: ``start_new_session`` makes the child the leader of its group,
    and Darwin answers EPERM, not ESRCH, when a group signal targets a group
    whose leader is a zombie, which a SIGTERM-killed leader is. Reaping it makes
    the signal legal and lets SIGKILL still reach the grandchildren behind it.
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

"""Running one child with its stdout on the terminal and its stderr inspected.

``nucleus.core.process.run`` captures both streams, which is right for a probe
and wrong for a rebuild: a build that prints nothing until it finishes looks
hung. The children here keep stdout inherited, forward every stderr line
unchanged, and keep a copy for the signature check that decides one retry.

Two callers share this: ``nucleus apply`` for its rebuild and the log tee, and
``nucleus utils shell run-nix`` for the script-facing runner. The two lines the
deadline path prints are supplied by the caller as ``notice`` and ``expired``,
because only the command knows its own label and its own error type.
"""

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NoReturn, TextIO

from nucleus.core import process

"""Public API of this module."""
__all__ = ("forward", "tee")

"""The heartbeat interval used when a caller passes none or a zero."""
_DEFAULT_INTERVAL = 30

"""How long a stalled command gets between SIGTERM and SIGKILL, in seconds."""
_TERM_GRACE = 1.0

"""The graceful and forced signals, named without ``signal.Signals`` lookups."""
_SIGTERM = 15

"""The forced signal number, which ends everything the deadline caught."""
_SIGKILL = 9

"""A reporter that writes one line and continues."""
type Reporter = Callable[[str], None]

"""A reporter that writes one line and abandons the run with status 124."""
type Expired = Callable[[int], NoReturn]


def forward(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    deadline: int = 0,
    interval: int = 30,
    marker: str | None = None,
    seen: Path | None = None,
    notice: Reporter | None = None,
    expired: Expired | None = None,
) -> process.Completed:
    """Run ``argv`` and return its status, forwarding output as it arrives.

    Every stderr line reaches this process's stderr as soon as the child writes
    it, and a line containing ``marker`` fills ``seen``. A ``seen`` marker needs
    ``notice`` for the heartbeat and a positive ``deadline`` needs ``expired``
    for the verdict, so a caller that asks for either without its reporter is
    refused rather than silently given the wrong one.
    """
    command = tuple(argv)
    if seen is not None and notice is None:
        raise ValueError("a seen marker needs a notice reporter")
    if deadline > 0 and expired is None:
        raise ValueError("a deadline needs an expiry reporter")
    child = subprocess.Popen(
        command,
        env=env,
        stdout=None,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=deadline > 0,
    )
    collected: list[str] = []
    pump = threading.Thread(
        target=_pump,
        args=(child.stderr, collected, marker, seen),
        daemon=True,
    )
    pump.start()
    status = _await(child, deadline, interval, seen, notice, expired)
    pump.join()
    return process.Completed(
        argv=command,
        returncode=status,
        stdout="",
        stderr="".join(collected),
    )


def tee(argv: Sequence[str], *, log: Path, env: Mapping[str, str] | None = None) -> int:
    """Run ``argv`` with stderr merged into stdout, copying both to ``log`` and here.

    This is the ``2>&1 | tee -a`` shape the post-apply steps used: the log line
    order matches the terminal's because one stream carries both.
    """
    command = tuple(argv)
    log.parent.mkdir(parents=True, exist_ok=True)
    child = subprocess.Popen(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = child.stdout
    if output is None:
        raise RuntimeError(f"{command[0]} was started without a readable stdout")
    with log.open("a", encoding="utf-8") as handle:
        for line in output:
            handle.write(line)
            handle.flush()
            sys.stdout.write(line)
            sys.stdout.flush()
    return child.wait()


def _pump(
    stream: TextIO | None,
    collected: list[str],
    marker: str | None,
    seen: Path | None,
) -> None:
    """Forward each stderr line, keep a copy, and mark ``seen`` on the marker."""
    if stream is None:
        return
    for line in stream:
        collected.append(line)
        sys.stderr.write(line)
        sys.stderr.flush()
        if marker is not None and seen is not None and marker in line:
            seen.write_text("seen\n", encoding="utf-8")


def _await(
    child: subprocess.Popen[str],
    deadline: int,
    interval: int,
    seen: Path | None,
    notice: Reporter | None,
    expired: Expired | None,
) -> int:
    """Poll ``child`` until it exits, enforcing the store-lock deadline."""
    step = interval if interval > 0 else _DEFAULT_INTERVAL
    started = time.monotonic()
    next_report = step
    while child.poll() is None:
        elapsed = int(time.monotonic() - started)
        if seen is not None and seen.is_file() and seen.stat().st_size > 0:
            if elapsed >= next_report and notice is not None:
                notice(
                    "waiting for the Nix store garbage collector lock "
                    f"(elapsed {elapsed}s, deadline {deadline}s)"
                )
                next_report += step
        if deadline > 0 and elapsed >= deadline and expired is not None:
            _stop(child)
            expired(deadline)
        time.sleep(1)
    return child.wait()


def _stop(child: subprocess.Popen[str]) -> None:
    """Send SIGTERM to the child's group, then SIGKILL after the grace period."""
    _signal_group(child, _SIGTERM)
    time.sleep(_TERM_GRACE)
    _signal_group(child, _SIGKILL)


def _signal_group(child: subprocess.Popen[str], number: int) -> None:
    """Signal the child's process group, treating a vanished group as done.

    WHY silent: the child has already outlived its deadline, so a signal that
    cannot be delivered must not replace the 124 verdict the caller reports.
    """
    try:
        os.kill(-child.pid, number)
    except ProcessLookupError, PermissionError:
        return

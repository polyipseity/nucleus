"""Running one child with its stdout on the terminal and its stderr inspected.

``nucleus.core.process.run`` captures both streams, which is right for a probe
and wrong for a rebuild: a build that prints nothing until it finishes looks
hung. The children here keep stdout inherited, forward every stderr line
unchanged, and keep a copy for the signature check that decides one retry.

Two callers share this: ``nucleus apply`` for its rebuild and the log tee, and
``nucleus utils shell run-nix`` for the script-facing runner. The two lines the
deadline path prints are supplied by the caller as ``notice`` and ``expired``,
because only the command knows its own label and its own error type.

The module also owns writing captured child output to this process's console,
which cannot always carry it: :func:`forward_text` picks the one replacement
policy every forwarder here uses.
"""

import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NoReturn, TextIO

from nucleus.core import process

"""Public API of this module."""
__all__ = ("forward", "forward_text", "tee")

"""The heartbeat interval used when a caller passes none or a zero."""
_DEFAULT_INTERVAL = 30

"""How long a stalled command gets between SIGTERM and SIGKILL, in seconds."""
_TERM_GRACE = 1.0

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
            forward_text(sys.stdout, line)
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
        forward_text(sys.stderr, line)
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
        if (
            seen is not None
            and seen.is_file()
            and seen.stat().st_size > 0
            and elapsed >= next_report
            and notice is not None
        ):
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
    """End the child and everything it started, allowing the grace period."""
    process.end_tree(child, grace=_TERM_GRACE)

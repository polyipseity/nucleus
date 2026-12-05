"""Nix store children: bounded collection, generation expiry, and duperemove.

``run_nix_gc_with_wait_progress`` in ``src/scripts/lib/gc-nix.sh`` stays for the
daily ``nix-store-gc.sh`` service, which still sources it. This module carries
the same behaviour for this command: the Nix GC lock wait becomes a heartbeat
with a deadline, and the child's output passes through unchanged.
"""

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from nucleus.core import process
from nucleus_gc import console, context, runner

"""Public API of this module."""
__all__ = ("collect_garbage", "duperemove", "expire_generations")

"""The default deadline for the whole collect-garbage run, in seconds."""
_DEFAULT_DEADLINE = 600

"""The default heartbeat interval, in seconds."""
_DEFAULT_INTERVAL = 30

"""The child's line that means it is waiting for the Nix GC lock."""
_LOCK_MARKER = "waiting for the big garbage collector lock"

"""The child's line that means the lock wait ended and the roots are being found."""
_ROOTS_MARKER = "finding garbage collector roots"

"""How long a child that outlived its deadline gets after SIGTERM, in seconds."""
_TERM_GRACE = 1.0

"""The poll interval of the supervising loop, in seconds."""
_POLL = 0.25

"""The signals the deadline sends, named without ``signal.Signals`` lookups."""
_SIGTERM = 15

"""The forced signal number, which ends everything the deadline caught."""
_SIGKILL = 9


def collect_garbage(expiry: str) -> int:
    """Run ``nix-collect-garbage --delete-older-than <expiry>`` with a bound.

    Returns the child's status, or 1 when the deadline expired and the child was
    stopped. Progress names the elapsed wait once the child is waiting for the
    Nix GC lock, and stops once it reports finding the collector roots.
    """
    deadline = _whole_seconds(
        os.environ.get("NUCLEUS_GC_LOCK_WAIT_DEADLINE"), _DEFAULT_DEADLINE
    )
    interval = _interval(os.environ.get("NUCLEUS_GC_LOCK_WAIT_PROGRESS_INTERVAL"))
    binary = os.environ.get("NUCLEUS_NIX_COLLECT_GARBAGE_BIN") or "nix-collect-garbage"
    child = subprocess.Popen(
        (binary, "--delete-older-than", expiry),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    waiting = _Waiting()
    pump = threading.Thread(target=_pump, args=(child.stdout, waiting), daemon=True)
    pump.start()
    started = time.monotonic()
    next_report = interval
    while child.poll() is None:
        elapsed = int(time.monotonic() - started)
        if waiting.lock and elapsed >= next_report:
            console.say(
                f"waiting for the Nix garbage collector lock (elapsed {elapsed}s)"
            )
            next_report += interval
        if deadline > 0 and elapsed >= deadline:
            console.warn(
                "timed out waiting for nix-collect-garbage after "
                f"{elapsed}s (Nix garbage collector lock)"
            )
            _stop(child)
            pump.join()
            return 1
        time.sleep(_POLL)
    pump.join()
    return child.wait()


def expire_generations(
    profile: Path,
    keep: str,
    age: str,
    *,
    dry_run: bool,
    sudo: bool = False,
    as_user: str | None = None,
) -> int:
    """Delete generations older than ``age`` and beyond the newest ``keep``.

    The intersection is two ``nix-env`` calls, as the shell made them. A missing
    profile or a missing ``nix-env`` is a skip with a line, never an error.
    """
    if not profile.exists():
        console.say(f"profile '{profile}' not found; skipping generation expiry")
        return 0
    nix_env = shutil.which("nix-env")
    if nix_env is None:
        console.say(f"nix-env unavailable; skipping generation expiry for '{profile}'")
        return 0
    if dry_run:
        hint = " (via sudo)" if sudo else ""
        console.dry_run(
            f"would expire generations on '{profile}' (keep newest {keep} AND "
            f"newer than {age}){hint}"
        )
        return 0
    for selector in (age, f"+{keep}"):
        status = process.run(
            _nix_env_argv(nix_env, profile, selector, sudo=sudo, as_user=as_user),
            check=False,
        ).returncode
        if status != 0:
            return status
    return 0


def duperemove(root: Path, *, dry_run: bool) -> int:
    """Run the btrfs deduplication helper after a successful collection.

    Applicability belongs to ``duperemove-store.sh``: it exits 0 on a non-Linux
    host, a missing ``/nix/store``, and a non-btrfs filesystem, and hard-errors
    only on a btrfs host without the binary. Gating here would report a false
    "unavailable" on every macOS run.
    """
    script = root / "src" / "scripts" / "services" / "duperemove-store.sh"
    if not script.is_file():
        console.error_line(f"duperemove-store.sh not found at {script}")
        return 1
    # WHY the empty fallback: the helper owns applicability, and an empty value is
    # "no binary found here", which it reports in its own words.
    binary = shutil.which("duperemove") or ""
    return runner.forward(
        (str(script), binary),
        env={**os.environ, "NUCLEUS_GC_DRY_RUN": "true" if dry_run else "false"},
    )


class _Waiting:
    """Whether the child is currently blocked on the Nix GC lock."""

    lock: bool = False


def _pump(stream: TextIO | None, waiting: _Waiting) -> None:
    """Forward each merged line and track whether the lock wait is in progress."""
    if stream is None:
        return
    for line in stream:
        sys.stdout.write(line)
        sys.stdout.flush()
        if _LOCK_MARKER in line:
            waiting.lock = True
        elif _ROOTS_MARKER in line:
            waiting.lock = False


def _stop(child: subprocess.Popen[str]) -> None:
    """Send SIGTERM to the child's group, then SIGKILL after the grace period."""
    _signal_group(child, _SIGTERM)
    time.sleep(_TERM_GRACE)
    _signal_group(child, _SIGKILL)
    child.wait()


def _signal_group(child: subprocess.Popen[str], number: int) -> None:
    """Signal the child's process group, treating a vanished group as done."""
    try:
        # WHY the negative pid: it is the portable spelling of `killpg`, which
        # `os` does not expose on Windows.
        os.kill(-child.pid, number)
    except ProcessLookupError, PermissionError:
        return


def _nix_env_argv(
    nix_env: str,
    profile: Path,
    selector: str,
    *,
    sudo: bool,
    as_user: str | None,
) -> Sequence[str]:
    """Return the ``nix-env`` invocation that deletes ``selector`` on ``profile``."""
    base = [nix_env, "-p", str(profile), "--delete-generations", selector]
    if as_user is not None:
        return context.run_as_user(as_user, base)
    if sudo:
        return ["sudo", "-H", *base]
    return base


def _whole_seconds(raw: str | None, default: int) -> int:
    """Return ``raw`` as whole seconds, or ``default`` when it is not one.

    ``gc-nix.sh`` accepted an optional leading hyphen and digits; every other
    value fell back to the default instead of failing the run.
    """
    if raw is None:
        return default
    body = raw.removeprefix("-")
    if not body or not (body.isascii() and body.isdigit()):
        return default
    return int(raw)


def _interval(raw: str | None) -> int:
    """Return the heartbeat interval, refusing zero and non-numbers as the shell did."""
    seconds = _whole_seconds(raw, _DEFAULT_INTERVAL)
    return _DEFAULT_INTERVAL if seconds <= 0 else seconds

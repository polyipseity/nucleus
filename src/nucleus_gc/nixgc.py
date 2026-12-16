"""Nix store children: bounded collection, generation expiry, and duperemove.

The daily ``nucleus-nix-store-gc`` service runs this command, so the Nix GC lock
wait is a heartbeat with a deadline and the child's output passes through
unchanged here.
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

from nucleus.core import fs, process
from nucleus.core.platform_ import Host, current_host
from nucleus.core.stream import forward_text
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

"""The command label the retired ``duperemove-store.sh`` derived from its filename."""
_DUPEREMOVE_LABEL = "duperemove-store"

"""The hash database a repeated duperemove run extends instead of rebuilding."""
_HASHFILE = Path("/var/lib/duperemove/hashfile")

"""The store tree the weekly deduplication walks."""
_STORE = Path("/nix/store")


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


def duperemove(*, dry_run: bool) -> int:
    """Deduplicate ``/nix/store`` in blocks, on the hosts that can.

    Applicability is decided here and nowhere else: a non-Linux host, a host with
    no ``/nix/store``, and a store on any filesystem but btrfs are all "not
    applicable" and exit 0, so a macOS or tmpfs run never reports a false
    failure. A btrfs store without an executable duperemove is the one real
    error, because there the weekly pass is expected to deduplicate.

    WHY the filesystem comes from ``findmnt``: the shell probe read the mount
    table the running host provides, and this process inherits the scheduler's
    PATH, so no second copy of the mountinfo grammar lives here. A probe that
    cannot run reads as undeterminable and skips, exactly as the shell's
    ``|| exit 0`` did.

    WHY the hashfile: duperemove is incremental only through it, so a weekly run
    that reused nothing would rescan the whole store.

    The shell derived its label from its own filename and honoured a caller's
    ``NUCLEUS_OUTPUT_LABEL``; the label is named here, so neither exists.

    Returns the child's status, so a failed pass fails the GC step.
    """
    if current_host() is not Host.LINUX:
        return 0
    if not _STORE.is_dir():
        return 0
    if _filesystem(_STORE) != "btrfs":
        return 0
    binary = shutil.which("duperemove")
    if binary is None:
        console.error_line(
            "duperemove is required on btrfs NixOS hosts but is not executable at "
            f"{process.executable('duperemove')}",
            label=_DUPEREMOVE_LABEL,
        )
        return 1
    if dry_run:
        console.dry_run(
            f"would run duperemove -dr --hashfile={_HASHFILE} {_STORE}",
            label=_DUPEREMOVE_LABEL,
        )
        return 0
    fs.ensure_dir(_HASHFILE.parent)
    console.say(f"running duperemove on {_STORE}", label=_DUPEREMOVE_LABEL)
    return runner.forward(
        (binary, "-dr", f"--hashfile={_HASHFILE}", str(_STORE)),
    )


def _filesystem(path: Path) -> str:
    """Return the filesystem type ``path`` is on, or ``""`` when it is undeterminable."""
    try:
        completed = process.run(
            ("findmnt", "-n", "-o", "FSTYPE", "-T", str(path)), check=False
        )
    except OSError:
        return ""
    if not completed.ok:
        return ""
    return completed.stdout.strip()


class _Waiting:
    """Whether the child is currently blocked on the Nix GC lock."""

    lock: bool = False


def _pump(stream: TextIO | None, waiting: _Waiting) -> None:
    """Forward each merged line and track whether the lock wait is in progress."""
    if stream is None:
        return
    for line in stream:
        forward_text(sys.stdout, line)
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

    WHY: a scheduled GC run must not fail on a malformed environment value. An
    optional leading hyphen and digits are accepted; every other value falls back
    to the default.
    """
    if raw is None:
        return default
    body = raw.removeprefix("-")
    if not body or not (body.isascii() and body.isdigit()):
        return default
    return int(raw)


def _interval(raw: str | None) -> int:
    """Return the heartbeat interval, refusing a zero or non-number in favour of the default."""
    seconds = _whole_seconds(raw, _DEFAULT_INTERVAL)
    return _DEFAULT_INTERVAL if seconds <= 0 else seconds

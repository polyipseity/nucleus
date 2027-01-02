"""Nix store children: bounded collection, generation expiry, and duperemove.

The daily ``nucleus-nix-store-gc`` service runs this command. The lock wait is
bounded only after the child reports waiting for the Nix garbage collector lock,
so a collection that never sees the lock marker runs to completion, and the
child's output passes through under the ``GC`` label.
"""

import os
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from nucleus.core import fs, nixconf, process, stream
from nucleus.core.identity import GC
from nucleus.core.platform_ import Host, current_host
from nucleus_gc import console, context

"""Public API of this module."""
__all__ = (
    "collect_garbage",
    "collect_garbage_config",
    "duperemove",
    "expire_generations",
)

"""The Nix config key the explicit collector overrides."""
_MIN_FREE_KEY = "min-free"

"""The ``min-free`` line every explicit collector child receives."""
_MIN_FREE_LINE = "min-free = 0"

"""The default deadline for the Nix GC lock wait, in seconds."""
_DEFAULT_DEADLINE = 600

"""The default progress report interval, in seconds."""
_DEFAULT_INTERVAL = 30

"""The child's line that means it is waiting for the Nix GC lock."""
_LOCK_MARKER = "waiting for the big garbage collector lock"

"""The child's line that means the lock wait ended and the roots are being found."""
_ROOTS_MARKER = "finding garbage collector roots"

"""The command label for the duperemove step."""
_DUPEREMOVE_LABEL = "duperemove"

"""The command label for generation expiry."""
_GENERATIONS_LABEL = "generations"

"""The hash database a repeated duperemove run extends instead of rebuilding."""
_HASHFILE = Path("/var/lib/duperemove/hashfile")

"""The store tree the weekly deduplication walks."""
_STORE = Path("/nix/store")


class _LockWaitExpired(Exception):
    """The observed Nix GC lock wait outlived its deadline."""


def _expired(wait: stream.WaitExpired) -> NoReturn:
    """Warn about the observed GC lock wait and end this collection with status 1."""
    console.warn(
        f"timed out waiting for the Nix store lock after {wait.waited}s, "
        f"deadline {wait.deadline}s, last output {wait.last_output_age:.0f}s ago"
    )
    raise _LockWaitExpired


def collect_garbage_config(inherited: str | None) -> str:
    """Return ``inherited`` with the required Nix features and ``min-free = 0``."""
    return "\n".join(
        _MIN_FREE_LINE if line.partition("=")[0].strip() == _MIN_FREE_KEY else line
        for line in nixconf.nix_config(inherited).splitlines()
    )


def collect_garbage(expiry: str) -> int:
    """Run ``nix-collect-garbage --delete-older-than <expiry>`` with a lock bound.

    Returns the child's status, or 1 when a wait after the lock marker outlived
    its deadline and the child was stopped. Progress names the elapsed wait from
    the lock marker until the child reports finding the collector roots. The
    child config sets ``min-free = 0`` so the explicit collector cannot trigger
    another collection that holds the same lock.
    """
    # WHY the clamp: a negative deadline disables the bound, matching a zero.
    deadline = max(
        0,
        _whole_seconds(
            os.environ.get("NUCLEUS_STORE_LOCK_DEADLINE"), _DEFAULT_DEADLINE
        ),
    )
    interval = _interval(os.environ.get("NUCLEUS_STORE_LOCK_PROGRESS_INTERVAL"))
    binary = os.environ.get("NUCLEUS_NIX_COLLECT_GARBAGE_BIN") or "nix-collect-garbage"
    deadline_text = f"deadline {deadline}s" if deadline > 0 else "no deadline"
    watch = stream.LockWatch(
        start_marker=_LOCK_MARKER,
        end_marker=_ROOTS_MARKER,
        deadline=deadline,
        interval=interval,
        on_wait=lambda elapsed: console.say(
            f"waiting for the Nix garbage collector lock, elapsed {elapsed}s, "
            f"{deadline_text}"
        ),
        on_expire=_expired,
    )
    env = {
        **os.environ,
        "NIX_CONFIG": collect_garbage_config(os.environ.get("NIX_CONFIG")),
    }
    try:
        completed = context.child(
            (binary, "--delete-older-than", expiry),
            display=stream.Display.LIVE,
            label=GC.name,
            env=env,
            merge=True,
            watch=watch,
            check=False,
        )
    except _LockWaitExpired:
        return 1
    return completed.returncode


def expire_generations(
    profile: Path,
    keep: str,
    age: str,
    *,
    dry_run: bool,
    sudo_prefix: Sequence[str] = (),
    as_user: str | None = None,
) -> int:
    """Delete generations older than ``age`` and beyond the newest ``keep``.

    The intersection is two ``nix-env`` calls. A missing profile or a missing
    ``nix-env`` reports a no-op line, never an error.
    """
    if not profile.exists():
        console.say(f"profile '{profile}' is not present, generation expiry is a no-op")
        return 0
    nix_env = shutil.which("nix-env")
    if nix_env is None:
        console.say(
            f"nix-env unavailable, generation expiry for '{profile}' is a no-op"
        )
        return 0
    if dry_run:
        hint = " (via sudo)" if sudo_prefix else ""
        console.dry_run(
            f"would expire generations on '{profile}', keep newest {keep} AND "
            f"newer than {age}{hint}"
        )
        return 0
    console.say(
        f"expiring generations on '{profile}', keep newest {keep} and newer than {age}",
        label=_GENERATIONS_LABEL,
    )
    for selector in (age, f"+{keep}"):
        status = context.child(
            _nix_env_argv(
                nix_env,
                profile,
                selector,
                sudo_prefix=sudo_prefix,
                as_user=as_user,
            ),
            display=stream.Display.LIVE,
            label=_GENERATIONS_LABEL,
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

    WHY the filesystem comes from ``findmnt``: it reads the mount table the
    running host provides, and this process inherits the scheduler's PATH, so no
    second copy of the mountinfo grammar lives here. A probe that cannot run
    reads as undeterminable and skips.

    WHY the hashfile: duperemove is incremental only through it, so a weekly run
    that reused nothing would rescan the whole store.

    The label is fixed here rather than derived from a filename or a caller's
    ``NUCLEUS_OUTPUT_LABEL``.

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
    console.say(f"deduplicating {_STORE}", label=_DUPEREMOVE_LABEL)
    return context.child(
        (binary, "-dr", f"--hashfile={_HASHFILE}", str(_STORE)),
        display=stream.Display.LIVE,
        label=_DUPEREMOVE_LABEL,
        check=False,
    ).returncode


def _filesystem(path: Path) -> str:
    """Return the filesystem type ``path`` is on, or ``""`` when it is undeterminable."""
    try:
        completed = context.child(
            ("findmnt", "-n", "-o", "FSTYPE", "-T", str(path)),
            display=stream.Display.HIDDEN,
            reason=stream.HiddenReason.PROTOCOL,
            label=GC.name,
            check=False,
        )
    except OSError:
        return ""
    if not completed.ok:
        return ""
    return completed.stdout.strip()


def _nix_env_argv(
    nix_env: str,
    profile: Path,
    selector: str,
    *,
    sudo_prefix: Sequence[str],
    as_user: str | None,
) -> Sequence[str]:
    """Return the ``nix-env`` invocation that deletes ``selector`` on ``profile``."""
    base = [nix_env, "-p", str(profile), "--delete-generations", selector]
    if as_user is not None:
        return context.run_as_user(as_user, base)
    if sudo_prefix:
        return [*sudo_prefix, "-H", *base]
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
    """Return the progress report interval, refusing a zero or non-number in favour of the default."""
    seconds = _whole_seconds(raw, _DEFAULT_INTERVAL)
    return _DEFAULT_INTERVAL if seconds <= 0 else seconds

"""The ``harness`` verb router: notification, approval, filter, and model verbs.

Every verb but ``report-sandbox`` hands off to a shipped implementation; the
router only selects the platform twin, forwards the child's streams, and
returns its exit code, which is what the shell command's ``exec`` did.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process
from nucleus_utils import sandbox, usage
from nucleus_utils.console import error

"""Public API of this module."""
__all__ = ("run",)

"""The source root beneath the checkout and the Nix application tree.

``nucleus_utils`` sits beside ``scripts``, so the notify and agent scripts keep
resolving from a source checkout and from the store alike.
"""
_SCRIPT_ROOT = Path(__file__).resolve().parents[1]

"""The verbs implemented as platform scripts under ``src/scripts/notify/harness``."""
_HOOK_VERBS = (
    "continue-turn",
    "decide-call",
    "request-approval",
    "send-notification",
)

"""Whether the hook twins this host dispatches to are the PowerShell ones."""
_WINDOWS = sys.platform == "win32"


def run(args: tuple[str, ...]) -> int:
    """Dispatch one harness verb, or print the harness help, and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.HARNESS)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "report-sandbox":
        return sandbox.run(rest)
    if verb == "merge-models":
        return _execute(
            (
                sys.executable,
                str(_SCRIPT_ROOT / "scripts" / "agents" / "merge-harness-models.py"),
                *rest,
            )
        )
    if verb == "check-deletion":
        bun = shutil.which("bun")
        if bun is None:
            error("bun not found in PATH")
            return 1
        return _execute(
            (
                bun,
                str(_SCRIPT_ROOT / "scripts" / "notify" / "filters" / "safe-delete.ts"),
                *rest,
            )
        )
    if verb in _HOOK_VERBS:
        return _run_hook(verb, rest)
    error(f"unknown harness verb: {verb}")
    sys.stderr.write(usage.HARNESS)
    return 1


def _run_hook(verb: str, args: tuple[str, ...]) -> int:
    """Hand ``verb`` off to the platform implementation under ``_SCRIPT_ROOT``."""
    if not _WINDOWS:
        return _execute((str(_script(verb, ".sh")), *args))
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        error("pwsh not found in PATH")
        return 1
    if verb == "request-approval":
        args = _normalize_approval(args)
    return _execute((pwsh, "-NoProfile", "-File", str(_script(verb, ".ps1")), *args))


def _script(verb: str, suffix: str) -> Path:
    """Return the shipped implementation of ``verb`` with the platform suffix."""
    return _SCRIPT_ROOT / "scripts" / "notify" / "harness" / f"{verb}{suffix}"


def _normalize_approval(args: tuple[str, ...]) -> tuple[str, ...]:
    """Replace a non-numeric timeout with ``-2`` so the resolver returns a typed error.

    WHY: the PowerShell twin did this before dispatch, and the resolver answers
    an invalid timeout with ``source: resolver-error`` instead of a parse error.
    """
    if len(args) >= 4 and not _is_whole_number(args[3]):
        return (*args[:3], "-2", *args[4:])
    return args


def _is_whole_number(value: str) -> bool:
    """Return whether ``value`` parses as an integer, as ``[int]`` did."""
    try:
        int(value)
    except ValueError:
        return False
    return True


def _execute(argv: tuple[str, ...]) -> int:
    """Run ``argv``, forward its streams, and return its exit code."""
    try:
        completed = process.run(argv, check=False)
    except OSError as exc:
        error(f"cannot run {argv[0]}: {exc}")
        return 1
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    if completed.returncode < 0:
        # WHY: a child killed by a signal reports -N; the shell convention for
        # that status is 128+N.
        return 128 - completed.returncode
    return completed.returncode

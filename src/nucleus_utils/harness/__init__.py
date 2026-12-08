"""The ``harness`` verb router: notification, approval, filter, and model verbs.

``continue-turn``, ``send-notification``, and ``report-sandbox`` run in process. The
two remaining hook verbs select a platform twin and forward its streams until they
are ported here, and the filter and model verbs hand off to the shipped ``bun`` and
Python programs they always did.
"""

import shutil
import sys
from pathlib import Path

from nucleus.core import process
from nucleus_utils import sandbox, usage
from nucleus_utils.console import error
from nucleus_utils.harness import continue_turn, send_notification

"""Public API of this module."""
__all__ = ("run",)

"""The source root beneath the checkout and the Nix application tree.

``nucleus_utils`` sits beside ``scripts``, so the notify and agent scripts keep
resolving from a source checkout and from the store alike.
"""
# WHY parents[2]: this module moved into the ``harness`` package, one level deeper.
_SCRIPT_ROOT = Path(__file__).resolve().parents[2]

"""The verbs still implemented as platform scripts under ``src/scripts/notify/harness``."""
_HOOK_VERBS = (
    "decide-call",
    "request-approval",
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
    if verb == "continue-turn":
        _wire()
        return continue_turn.run(rest, _read_payload())
    if verb == "send-notification":
        return send_notification.run(rest, _read_payload())
    if verb in _HOOK_VERBS:
        return _run_hook(verb, rest)
    error(f"unknown harness verb: {verb}")
    sys.stderr.write(usage.HARNESS)
    return 1


def _wire() -> None:
    """Connect the in-process hooks to the router they cannot import back."""
    if continue_turn._notifier is None:  # noqa: SLF001 # WHY: wiring state, not behaviour.
        continue_turn.wire(notify=_notify, sandbox=_report_sandbox)


def _notify(harness: str, *, piped: bool) -> int:
    """Announce a finished turn through the hook verb that still owns it.

    ``piped`` records whether a payload arrived; the notification reads stdin for
    its default body either way, and an empty payload still means the turn ended.
    """
    del piped
    return run(("send-notification", harness, "done"))


def _report_sandbox(harness: str) -> object:
    """Record one sandbox observation through the verb that owns it."""
    return sandbox.run((harness, "--format", "check"))


def _read_payload() -> str:
    """Return the hook payload on stdin, or the empty string when there is none."""
    if sys.stdin is None or sys.stdin.isatty():
        return ""
    try:
        return sys.stdin.read()
    except OSError:
        # WHY: a harness that runs the hook with no attached stdin still expects the
        # notification, and an unreadable stdin means an empty payload, not a failure.
        return ""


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

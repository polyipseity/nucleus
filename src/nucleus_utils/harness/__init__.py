"""The ``harness`` verb router: notification, approval, filter, and model verbs.

Every hook verb and ``report-sandbox`` runs in process. The filter and model verbs
hand off to the shipped ``bun`` and Python programs they always did.
"""

import shutil
import sys
from pathlib import Path
from typing import cast

from nucleus.core import harness_models, process, stream
from nucleus_utils import sandbox, usage
from nucleus_utils.console import error
from nucleus_utils.harness import (
    continue_turn,
    decide_call,
    request_approval,
    send_notification,
)

"""Public API of this module."""
__all__ = ("run",)

"""The source root beneath the checkout and the Nix application tree.

``nucleus_utils`` sits beside ``scripts``, so the notify and agent scripts keep
resolving from a source checkout and from the store alike.
"""
# WHY parents[2]: this module moved into the ``harness`` package, one level deeper.
_SCRIPT_ROOT = Path(__file__).resolve().parents[2]


def run(args: tuple[str, ...]) -> int:
    """Dispatch one harness verb, or print the harness help, and return its exit code."""
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(usage.HARNESS)
        return 0
    verb = args[0]
    rest = args[1:]
    if verb == "report-sandbox":
        return sandbox.run(rest)
    if verb == "provision-models":
        return _provision_models(rest)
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
    if verb == "decide-call":
        return decide_call.run(rest, _read_payload())
    if verb == "request-approval":
        return request_approval.run(rest, _read_payload())
    error(f"unknown harness verb: {verb}")
    sys.stderr.write(usage.HARNESS)
    return 1


def _provision_models(args: tuple[str, ...]) -> int:
    """Create each harness's config directory, then merge its model slots.

    The positional contract keeps the shell's argument order: ``<repo-root>
    <host> <home> <python> [master-key-file]``. ``<python>`` is the interpreter the
    merge runs on, which the POSIX activation passes as the pinned environment's
    binary and the Windows apply resolves from the USER root.
    """
    if len(args) not in (4, 5):
        error(
            "usage: nucleus utils harness provision-models <repo-root> <host> "
            "<home> <python> [master-key-file]"
        )
        return 1
    try:
        harness_models.converge(
            Path(args[0]),
            args[1],
            Path(args[2]),
            enabled=True,
            python=Path(args[3]),
            master_key_file=Path(args[4]) if len(args) == 5 else None,
        )
    except harness_models.HarnessModelsError as cause:
        error(str(cause))
        return 1
    return 0


def _wire() -> None:
    """Connect the in-process hooks to the router they cannot import back."""
    if continue_turn._notifier is None:  # WHY: wiring state, not behaviour.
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
        return cast("str", sys.stdin.read())
    except OSError:
        # WHY: a harness that runs the hook with no attached stdin still expects the
        # notification, and an unreadable stdin means an empty payload, not a failure.
        return ""


def _execute(argv: tuple[str, ...]) -> int:
    """Run ``argv``, forward its streams, and return its exit code."""
    try:
        completed = process.run(argv, check=False)
    except OSError as exc:
        error(f"cannot run {argv[0]}: {exc}")
        return 1
    stream.forward_text(sys.stdout, completed.stdout)
    stream.forward_text(sys.stderr, completed.stderr)
    if completed.returncode < 0:
        # WHY: a child killed by a signal reports -N; the shell convention for
        # that status is 128+N.
        return 128 - completed.returncode
    return completed.returncode

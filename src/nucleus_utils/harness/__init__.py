"""The ``harness`` verb router: notification, approval, filter, and model verbs.

Every hook verb, ``report-sandbox``, and ``merge-models`` run in process. The
filter verb hands off to the shipped ``bun`` program.
"""

import shutil
import sys
from pathlib import Path
from typing import cast

from nucleus.core import harness_models, merge_harness_models, stream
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

"""The label every harness hook command line carries."""
_LABEL = "harness"

"""The shipped deletion filter beside this package."""
_FILTER = Path(__file__).resolve().parent / "filters" / "safe-delete.ts"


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
        return merge_harness_models.main(rest)
    if verb == "check-deletion":
        bun = shutil.which("bun")
        if bun is None:
            error("bun not found in PATH")
            return 1
        return _execute((bun, str(_FILTER), *rest))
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

    The positional contract is ``<repo-root> <host> <home> [master-key-file]``.
    """
    if len(args) not in (3, 4):
        error(
            "usage: nucleus utils harness provision-models <repo-root> <host> "
            "<home> [master-key-file]"
        )
        return 1
    try:
        harness_models.converge(
            Path(args[0]),
            args[1],
            Path(args[2]),
            enabled=True,
            master_key_file=Path(args[3]) if len(args) == 4 else None,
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
        completed = stream.run(
            argv,
            display=stream.Display.HIDDEN,
            label=_LABEL,
            reason=stream.HiddenReason.PROTOCOL,
            check=False,
        )
    except OSError as exc:
        error(f"cannot run {argv[0]}: {exc}")
        return 1
    stream.forward_text(sys.stdout, completed.stdout)
    stream.forward_text(sys.stderr, completed.stderr)
    if completed.returncode < 0:
        # WHY: a child killed by a signal reports -N; the POSIX convention for
        # that status is 128+N.
        return 128 - completed.returncode
    return completed.returncode

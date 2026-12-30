"""The ``harness`` verb router: notification, approval, filter, and model verbs.

Every hook verb, ``report-sandbox``, and ``merge-models`` run in process. The
filter verb hands off to the shipped ``bun`` program.
"""

import shutil
import sys
from pathlib import Path
from typing import cast

from nucleus.core import cli as core_cli
from nucleus.core import harness_models, merge_harness_models, stream
from nucleus.core.cli import Parsed
from nucleus_utils import sandbox
from nucleus_utils.console import error
from nucleus_utils.harness import (
    continue_turn,
    decide_call,
    request_approval,
    send_notification,
)
from nucleus_utils.spec import require_action

"""Public API of this module."""
__all__ = ("run",)

"""The label every harness hook command line carries."""
_LABEL = "harness"

"""The shipped deletion filter beside this package."""
_FILTER = Path(__file__).resolve().parent / "filters" / "safe-delete.ts"


def run(parsed: Parsed) -> int:
    """Dispatch one harness verb from the parsed invocation."""
    verb = require_action(
        parsed,
        (
            "send-notification",
            "decide-call",
            "request-approval",
            "continue-turn",
            "report-sandbox",
            "check-deletion",
            "merge-models",
            "provision-models",
        ),
    )
    if verb == "report-sandbox":
        return sandbox.run(parsed)
    if verb == "provision-models":
        return _provision_models(parsed)
    if verb == "merge-models":
        return _merge_models(parsed)
    if verb == "check-deletion":
        bun = shutil.which("bun")
        if bun is None:
            error("bun not found in PATH")
            return 1
        arguments: list[str] = [bun, str(_FILTER)]
        if "settings" in parsed.values:
            arguments.extend(("--settings", core_cli.value(parsed, "settings")))
        if "command" in parsed.values:
            arguments.extend(("--command", core_cli.value(parsed, "command")))
        if core_cli.flag(parsed, "hook"):
            arguments.append("--hook")
        return _execute(tuple(arguments))
    payload = _read_payload()
    harness = core_cli.value(parsed, "harness") if "harness" in parsed.values else ""
    if verb == "continue-turn":
        _wire()
        return continue_turn.run(harness, payload)
    if verb == "send-notification":
        return send_notification.run(
            harness,
            core_cli.value(parsed, "event"),
            core_cli.value(parsed, "text") if "text" in parsed.values else "",
            core_cli.flag(parsed, "json"),
            payload,
        )
    if verb == "decide-call":
        return decide_call.run(harness, payload)
    if verb == "request-approval":
        return request_approval.run(
            harness,
            core_cli.value(parsed, "tool") if "tool" in parsed.values else "",
            core_cli.value(parsed, "summary") if "summary" in parsed.values else "",
            core_cli.value(parsed, "timeout-seconds")
            if "timeout-seconds" in parsed.values
            else "",
            payload,
        )
    raise RuntimeError(f"unexpected harness command {verb}")


def _provision_models(parsed: Parsed) -> int:
    """Create each harness's config directory, then merge its model slots."""
    master_key = (
        Path(core_cli.value(parsed, "master-key-file"))
        if "master-key-file" in parsed.values
        else None
    )
    try:
        # WHY live: activation passes the flake's read-only store snapshot, while
        # the registry and payloads are edited in the checkout.
        harness_models.converge_live(
            Path(core_cli.value(parsed, "repo-root")),
            core_cli.value(parsed, "host"),
            Path(core_cli.value(parsed, "home")),
            enabled=True,
            master_key_file=master_key,
        )
    except harness_models.HarnessModelsError as cause:
        error(str(cause))
        return 1
    return 0


def _merge_models(parsed: Parsed) -> int:
    """Merge LiteLLM model slots from the parsed invocation options."""
    return merge_harness_models.merge_options(
        check=core_cli.flag(parsed, "check"),
        registry=Path(core_cli.value(parsed, "registry"))
        if "registry" in parsed.values
        else None,
        home=Path(core_cli.value(parsed, "home")) if "home" in parsed.values else None,
        repo_root=Path(core_cli.value(parsed, "repo_root"))
        if "repo_root" in parsed.values
        else None,
        harness=core_cli.values(parsed, "harness"),
        host=core_cli.value(parsed, "host") if "host" in parsed.values else None,
        litellm_master_key_file=Path(core_cli.value(parsed, "litellm_master_key_file"))
        if "litellm_master_key_file" in parsed.values
        else None,
    )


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
    return send_notification.run(harness, "done", "", False, _read_payload())


def _report_sandbox(harness: str) -> object:
    """Record one sandbox observation through the verb that owns it."""
    return sandbox.report(harness, output_format="check")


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

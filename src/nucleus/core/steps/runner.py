"""Step execution: filtering, ordering, the deadline, and child processes."""

import inspect
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from nucleus.core import output, process
from nucleus.core.context import Context, ContextValue
from nucleus.core.jsonio import JSON, dumps
from nucleus.core.output import Level
from nucleus.core.platform_ import Host
from nucleus.core.steps.registry import Mode, Scope, Step

"""Public API of this module."""
__all__ = ("run", "run_in_child")

"""The hosts each timeout scope covers; ``Scope.ANY`` covers every host."""
_SCOPE_HOSTS: Mapping[Scope, frozenset[Host]] = MappingProxyType(
    {
        Scope.DARWIN: frozenset({Host.MACOS}),
        Scope.LINUX: frozenset({Host.LINUX}),
        Scope.POSIX: frozenset({Host.MACOS, Host.LINUX}),
        Scope.WINDOWS: frozenset({Host.WINDOWS}),
    }
)

"""The program a child interpreter runs: import the step's module, find the step
by id, and call it with the context decoded from the payload."""
_BOOTSTRAP = """\
import importlib
import json
import sys
from pathlib import Path

from nucleus.core.context import Context
from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots
from nucleus.core.steps import registered

module_name, step_id, payload = sys.argv[1:4]
importlib.import_module(module_name)
document = json.loads(payload)
context = Context(
    host=Host(document["host"]),
    roots=Roots(
        user=Path(document["roots"]["user"]),
        system=Path(document["roots"]["system"]),
    ),
    values={
        key: Path(value["path"]) if isinstance(value, dict) else value
        for key, value in document["values"].items()
    },
)
step = next(item for item in registered() if item.id == step_id)
raise SystemExit(step.run(context))
"""


def run(
    steps: Sequence[Step],
    context: Context,
    *,
    mode: Mode = Mode.ANY,
    platform: Host | None = None,
    base_timeout: float | None = None,
) -> int:
    """Run the selected steps in number order and return the first non-zero code.

    A step runs when its platform is ``None`` or the selected one and its mode is
    ``ANY`` or the selected one; ``platform`` defaults to ``context.host``. Each
    executed step prints one F2 marker, and a failure prints one F1 error line
    naming the step before the run stops; a step that raises is such a failure
    and returns ``1``. The deadline is ``base_timeout`` scaled by the step's
    multiplier when the selected platform falls in the multiplier's scope; a
    zero or absent ``base_timeout`` sets no limit.
    """
    selected = context.host if platform is None else platform
    paint = output.palette()
    for step in sorted(steps, key=lambda item: item.number):
        if not _matches_platform(step, selected) or not _matches_mode(step, mode):
            continue
        sys.stdout.write(
            output.format_step_marker(step.number, step.name, paint=paint) + "\n"
        )
        # WHY flush: stderr is unbuffered, so a failure line would otherwise
        # reach a combined capture before the marker of the step that failed.
        sys.stdout.flush()
        deadline = _effective_timeout(step, selected, base_timeout)
        started = time.monotonic()
        try:
            code = step.run(context)
        except Exception as exc:
            # WHY catch every Exception: the shell turned a crashing step into a
            # failed step, and an uncaught traceback would skip the deadline
            # check and the F1 line. An interrupt is a BaseException, so it
            # still interrupts.
            _report(step, f"raised {type(exc).__name__}: {exc}", paint)
            return 1
        elapsed = time.monotonic() - started
        # WHY after the call: the step runs in this process, so the deadline is
        # checked once it returns; run_in_child is the killable path.
        if deadline is not None and elapsed > deadline:
            raise TimeoutError(f"step {step.id} exceeded its {deadline:g}s timeout")
        if code != 0:
            _report(step, f"exited with status {code}", paint)
            return code
    return 0


def run_in_child(step: Step, context: Context, *, timeout: float | None = None) -> int:
    """Run ``step`` in a fresh interpreter and return the code it exits with.

    The child imports the module that defines the step, looks the step up by id
    in its own registry, and calls it with the encoded context. Both child
    streams are forwarded, so a failed import shows its traceback instead of
    vanishing into an unexplained exit status. A child that overruns ``timeout``
    is killed, reported with one F1 error line naming the step and the deadline,
    and returns ``124``, the code the shell's runner used.
    """
    paint = output.palette()
    try:
        completed = process.run(
            [
                sys.executable,
                "-c",
                _BOOTSTRAP,
                _module_name(step),
                step.id,
                dumps(_encode_context(context)),
            ],
            check=False,
            timeout=timeout,
        )
    except TimeoutError:
        # WHY widen: `process.run` only times out when it was given a deadline,
        # so a `None` here means the error is not the one this branch reports.
        if timeout is None:
            raise
        _report(step, f"exceeded its {timeout:g}s timeout", paint)
        return 124
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    return completed.returncode


def _report(step: Step, message: str, paint: output.Palette) -> None:
    """Write one F1 error line naming ``step`` and ``message`` to stderr."""
    output.emit(
        step.id,
        message,
        level=Level.ERROR,
        palette=paint,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def _matches_platform(step: Step, platform: Host) -> bool:
    """Return whether ``step`` runs on ``platform``."""
    return step.platform is None or step.platform == platform


def _matches_mode(step: Step, mode: Mode) -> bool:
    """Return whether ``step`` runs in the selected ``mode``."""
    return step.mode is Mode.ANY or step.mode == mode


def _effective_timeout(
    step: Step, host: Host, base_timeout: float | None
) -> float | None:
    """Return the deadline for ``step`` on ``host``, or ``None`` when unlimited."""
    if base_timeout is None or base_timeout == 0:
        return None
    if _timeout_applies(step.timeout_scope, host):
        return base_timeout * step.timeout_multiplier
    return base_timeout


def _timeout_applies(scope: Scope, host: Host) -> bool:
    """Return whether a multiplier scoped to ``scope`` applies on ``host``."""
    return scope is Scope.ANY or host in _SCOPE_HOSTS[scope]


def _module_name(step: Step) -> str:
    """Return the module that defines ``step``, which its child imports first."""
    module = inspect.getmodule(step.run)
    if module is None:
        raise ValueError(f"step {step.id!r} is not defined in an imported module")
    return module.__name__


def _encode_context(context: Context) -> JSON:
    """Return ``context`` as JSON, marking every ``Path`` so the child restores it."""
    return {
        "host": context.host.value,
        "roots": {
            "user": str(context.roots.user),
            "system": str(context.roots.system),
        },
        "values": {key: _encode_value(value) for key, value in context.values.items()},
    }


def _encode_value(value: ContextValue) -> JSON:
    """Return ``value`` as JSON, replacing a ``Path`` with a marker object."""
    if isinstance(value, Path):
        return {"path": str(value)}
    return value

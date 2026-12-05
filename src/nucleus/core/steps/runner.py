"""The runner loop: schedule, dispatch, failure policy, and the summary.

Both step commands drive this one loop. What they genuinely differ in is
declared by :class:`Policy`: ``check`` prints a step's header just before it
starts and runs the caller's selection order, while ``test`` prints every skip
header before dispatch, captures each body for replay, streams a heartbeat, and
stops at the first failure. The loop owns the schedule, the skip headers, the
timing, and the summary; a command owns only how a step is executed and how its
output is worded.
"""

import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from nucleus.core import output
from nucleus.core.output import Palette
from nucleus.core.steps.execute import effective_timeout
from nucleus.core.steps.registry import Outcome, Status, Step
from nucleus.core.steps.report import Capture, Reporter
from nucleus.core.steps.select import skip_state

"""Public API of this module."""
__all__ = ("Headers", "Order", "Policy", "run")


class Headers(StrEnum):
    """When a step's F3 header is written: just before it, or all skips up front."""

    INLINE = "inline"
    UPFRONT = "upfront"


class Order(StrEnum):
    """The order steps are dispatched in: the caller's selection, or step number."""

    NUMBER = "number"
    SELECTED = "selected"


@dataclass(frozen=True, slots=True)
class Policy:
    """One command's dispatch policy, as the loop's knobs.

    ``capture`` keeps each body's output for replay, ``progress`` writes the
    heartbeat lines, ``fail_fast`` stops at the first failure, ``bound_return``
    checks the wall clock after an in-process body returns, and ``scale_timeout``
    applies the step's multiplier to the base deadline.
    """

    order: Order = Order.NUMBER
    headers: Headers = Headers.UPFRONT
    capture: bool = False
    fail_fast: bool = False
    progress: bool = False
    bound_return: bool = True
    scale_timeout: bool = True


def run[ContextT](
    steps: Sequence[Step[ContextT]],
    chosen: Sequence[Step[ContextT]],
    *,
    explicit: bool,
    scoped: bool,
    base_timeout: float | None,
    execute: Callable[
        [Step[ContextT], float | None], tuple[Outcome[ContextT], Capture]
    ],
    reporter: Reporter,
    policy: Policy,
    unmet: Callable[[str], bool] = lambda _token: False,
    verbose_ids: Sequence[str] = (),
    verbose_key: Callable[[Step[ContextT]], str] = lambda step: step.id,
    replay: Callable[[Outcome[ContextT], Capture], bool] | None = None,
) -> int:
    """Dispatch ``chosen`` and return 1 when any step failed, 0 otherwise.

    Every discovered step gets a state: an exactly named step when ``explicit``
    is set, otherwise the reason ``skip_state`` reports. A step whose state is a
    reason is skipped with that reason in its header and a dash row. The loop
    prints the skip headers where the policy says, dispatches the runnable steps,
    and closes with the summary; ``replay`` decides which captures the summary
    carries, and ``verbose_ids`` streams a capture as the step ends. A command
    that streams by another name passes ``verbose_key``: ``test`` streams by id
    while ``check`` streams by number.
    """
    paint = output.palette()
    ordered = (
        tuple(sorted(steps, key=lambda step: step.number))
        if policy.order is Order.NUMBER
        else tuple(steps)
    )
    selection = {step.number for step in chosen}
    states: dict[int, str | None] = {}
    for step in ordered:
        if explicit:
            states[step.number] = None if step.number in selection else "not-selected"
        else:
            states[step.number] = skip_state(step, scoped=scoped, unmet=unmet)
    outcomes: dict[int, Outcome[ContextT]] = {}
    captures: dict[int, Capture] = {}
    if policy.headers is Headers.UPFRONT:
        for step in ordered:
            state = states[step.number]
            if state is None:
                continue
            reporter.header(step, paint, state=state)
            outcomes[step.number] = Outcome(
                step=step, status=Status.SKIP, detail=state, seconds=0.0
            )
    schedule = _schedule(ordered, chosen, states, policy)
    total = sum(1 for step in schedule if states[step.number] is None)
    started = time.monotonic()
    index = 0
    for step in schedule:
        state = states[step.number]
        if policy.headers is Headers.INLINE:
            reporter.header(step, paint, state=state)
        if state is not None:
            outcomes[step.number] = Outcome(
                step=step, status=Status.SKIP, detail=state, seconds=0.0
            )
            continue
        index += 1
        if policy.progress:
            reporter.message(
                f"[{index}/{total}] step {step.number:02d} {step.name} started",
                paint=paint,
            )
        deadline = (
            effective_timeout(base_timeout, step)
            if policy.scale_timeout
            else base_timeout
        )
        outcome, capture = execute(step, deadline)
        outcomes[step.number] = outcome
        if policy.capture:
            captures[step.number] = capture
            if _is_verbose(step, verbose_ids, verbose_key):
                # WHY the branch: a reporter that marks its own lines (``check``)
                # captured them already marked, so the stream repeats them as the
                # summary would; one that does not (``test``) marks them here and
                # sends them to stderr, keeping its own stdout clean.
                if reporter.marker:
                    reporter.capture(capture, paint=paint)
                else:
                    reporter.capture(
                        capture, paint=paint, marker=step.number, stream=sys.stderr
                    )
        if policy.progress:
            reporter.message(
                f"step {step.number:02d} finished ({_duration(outcome.seconds)})",
                paint=paint,
            )
        if outcome.status is Status.FAIL and policy.fail_fast:
            _report_fail_fast(step, outcome, capture, reporter, paint)
            return 1
    wall_seconds = time.monotonic() - started
    table = tuple(
        outcomes.get(
            step.number,
            Outcome(step=step, status=Status.SKIP, detail="not-selected", seconds=0.0),
        )
        for step in ordered
    )
    reporter.summary(
        table,
        paint=paint,
        wall_seconds=wall_seconds,
        captures=captures if policy.capture else None,
        replay=replay,
    )
    failed = any(outcome.status is Status.FAIL for outcome in table)
    return 1 if failed else 0


def _schedule[ContextT](
    steps: Sequence[Step[ContextT]],
    chosen: Sequence[Step[ContextT]],
    states: dict[int, str | None],
    policy: Policy,
) -> tuple[Step[ContextT], ...]:
    """Return the steps the loop walks, in the policy's order."""
    if policy.headers is Headers.INLINE and policy.order is Order.SELECTED:
        return tuple(chosen)
    return tuple(step for step in steps if states[step.number] is None)


def _report_fail_fast[ContextT](
    step: Step[ContextT],
    outcome: Outcome[ContextT],
    capture: Capture,
    reporter: Reporter,
    paint: Palette,
) -> None:
    """Write the one-row abort report a fail-fast run ends with.

    ``_report_fail_fast`` printed no totals: the run never reached the summary,
    so there was no honest sum of steps or wall clock to print.
    """
    reporter.blank()
    reporter.row(outcome, paint)
    reporter.capture(capture, paint=paint)
    reporter.blank()
    reporter.failure((step.number,), paint=paint)


def _is_verbose[ContextT](
    step: Step[ContextT],
    verbose_ids: Sequence[str],
    key: Callable[[Step[ContextT]], str],
) -> bool:
    """Return whether this step's output streams while it runs.

    The wildcard streams every step; otherwise ``key`` names the step the way
    the caller spelled it in ``--verbose=<ids>``.
    """
    return "*" in verbose_ids or key(step) in verbose_ids


def _duration(seconds: float) -> str:
    """Return a duration in the shell runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"

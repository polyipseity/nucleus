"""The runner loop: schedule, dispatch, failure policy, and the summary.

Both step commands drive this one loop. What they genuinely differ in is
declared by :class:`Policy`: ``check`` runs the caller's selection order, while
``test`` runs step number order, streams progress, and stops at the first
failure. The loop owns the schedule, the labelled skip and progress lines, the
timing, and the summary; a command owns only how a step is executed and how its
output is worded.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from nucleus.core import output
from nucleus.core.output import Palette
from nucleus.core.steps.execute import effective_timeout
from nucleus.core.steps.registry import Outcome, Status, Step
from nucleus.core.steps.report import Reporter, step_label
from nucleus.core.steps.select import skip_states

"""Public API of this module."""
__all__ = ("Order", "Policy", "run")


class Order(StrEnum):
    """The order steps are dispatched in: the caller's selection, or step number."""

    NUMBER = "number"
    SELECTED = "selected"


@dataclass(frozen=True, slots=True)
class Policy:
    """One command's dispatch policy, as the loop's knobs.

    ``progress`` writes a start line and a finish line for each step, ``quiet``
    suppresses those lines and the passing verdict while leaving errors, skips,
    and the table untouched, ``fail_fast`` stops at the first failure,
    ``bound_return`` checks the wall clock after an in-process body returns, and
    ``scale_timeout`` applies the step's multiplier to the base deadline.
    """

    order: Order = Order.NUMBER
    fail_fast: bool = False
    progress: bool = False
    quiet: bool = False
    bound_return: bool = True
    scale_timeout: bool = True


def run[ContextT](
    steps: Sequence[Step[ContextT]],
    chosen: Sequence[Step[ContextT]],
    *,
    explicit: bool,
    scoped: bool,
    base_timeout: float | None,
    execute: Callable[[Step[ContextT], float | None], Outcome[ContextT]],
    reporter: Reporter,
    policy: Policy,
    unmet: Callable[[str], bool] = lambda _token: False,
) -> int:
    """Dispatch ``chosen`` and return 1 when any step failed, 0 otherwise.

    Every discovered step gets a state: an exactly named step when ``explicit``
    is set, otherwise the reason ``skip_state`` reports. Each chosen step whose
    state is a reason is skipped with a labelled line naming that reason and a
    dash row; undispatched steps still get dash rows in the table. Runnable steps
    run live, and the run closes with the summary.
    """
    paint = output.palette()
    ordered = (
        tuple(sorted(steps, key=lambda step: step.number))
        if policy.order is Order.NUMBER
        else tuple(steps)
    )
    states = skip_states(ordered, chosen, explicit=explicit, scoped=scoped, unmet=unmet)
    outcomes: dict[int, Outcome[ContextT]] = {}
    schedule = _schedule(chosen, policy)
    started = time.monotonic()
    index = 0
    for step in schedule:
        label = step_label(reporter.command, step.number, step.id or step.name)
        state = states[step.number]
        if state is not None:
            reporter.message(state, label=label, paint=paint)
            outcomes[step.number] = Outcome(
                step=step, status=Status.SKIP, detail=state, seconds=0.0
            )
            continue
        index += 1
        if policy.progress and not policy.quiet:
            reporter.message("started", label=label, paint=paint)
        deadline = (
            effective_timeout(base_timeout, step)
            if policy.scale_timeout
            else base_timeout
        )
        outcome = execute(step, deadline)
        outcomes[step.number] = outcome
        if policy.progress and not policy.quiet:
            reporter.message(
                f"finished ({_duration(outcome.seconds)})", label=label, paint=paint
            )
        if outcome.status is Status.FAIL and policy.fail_fast:
            _report_fail_fast(step, outcome, reporter, paint)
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
        quiet=policy.quiet,
    )
    failed = any(outcome.status is Status.FAIL for outcome in table)
    return 1 if failed else 0


def _schedule[ContextT](
    chosen: Sequence[Step[ContextT]],
    policy: Policy,
) -> tuple[Step[ContextT], ...]:
    """Return the steps the loop walks, in the policy's order."""
    if policy.order is Order.SELECTED:
        return tuple(chosen)
    return tuple(sorted(chosen, key=lambda step: step.number))


def _report_fail_fast[ContextT](
    step: Step[ContextT],
    outcome: Outcome[ContextT],
    reporter: Reporter,
    paint: Palette,
) -> None:
    """Write the one-row abort report a fail-fast run ends with.

    The run never reaches the summary, so this report prints no totals: there is
    no honest sum of steps or wall clock to print.
    """
    reporter.blank()
    reporter.row(outcome, paint)
    reporter.blank()
    reporter.failure((step,), paint=paint)


def _duration(seconds: float) -> str:
    """Return a duration in the runner's ``S.mmm s`` shape."""
    return f"{seconds:.3f} s"

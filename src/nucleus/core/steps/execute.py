"""Running one step: capture, the deadline, and the timeout multiplier.

A step runs in this process, so nothing can kill its body from outside; a body
that shells out gives every child the context's remaining time, and the deadline
below stays as the backstop for a body that overruns on its own. A command
chooses whether the body's two streams are captured into one buffer (``test``)
or reach the console as they are written (``check``).
"""

import contextlib
import io
import sys
import time
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from nucleus.core.platform_ import Host
from nucleus.core.steps.registry import Outcome, Scope, Status, Step
from nucleus.core.steps.report import Capture, Reporter, section_title

"""Public API of this module."""
__all__ = ("RunnerError", "effective_timeout", "execute")


"""The hosts each timeout scope covers; ``Scope.ANY`` covers every host."""
_SCOPE_HOSTS: Mapping[Scope, frozenset[Host]] = MappingProxyType(
    {
        Scope.DARWIN: frozenset({Host.MACOS}),
        Scope.LINUX: frozenset({Host.LINUX}),
        Scope.POSIX: frozenset({Host.MACOS, Host.LINUX}),
        Scope.WINDOWS: frozenset({Host.WINDOWS}),
    }
)


class RunnerError(Exception):
    """The runner could not prepare or start a step."""


def effective_timeout[ContextT](
    base: float | None, step: Step[ContextT], *, host: Host | None = None
) -> float | None:
    """Return ``step``'s deadline, or ``None`` when the run sets none.

    The multiplier scales the base when ``host`` is absent or falls inside the
    multiplier's scope, and a positive base never yields a bound below one
    second. A zero or negative base stays unlimited or negative, exactly as the
    caller asked.
    """
    if base is None:
        return None
    if base <= 0:
        return base
    scaled = base
    if host is None or _timeout_applies(step.scope, host):
        scaled = base * step.multiplier
    return max(round(scaled), 1)


def execute[ContextT](
    step: Step[ContextT],
    context: ContextT,
    *,
    timeout: float | None,
    capture: bool,
    reporter: Reporter,
    arguments: Sequence[str] = (),
    bound_return: bool = True,
) -> tuple[Outcome[ContextT], Capture]:
    """Run ``step``'s body and return its verdict and the output it wrote.

    ``capture`` redirects both streams into one buffer, because
    ``step-runner.sh`` sent both through one FIFO and the replay therefore
    interleaved them in the order they were written; otherwise the body writes
    straight to the console. A zero exit is a pass and any other exit is a
    failure. ``arguments`` are the caller's positional paths, which the body
    receives after its own inputs. ``timeout`` of ``None`` sets no deadline, and
    ``bound_return`` checks the wall clock once the body returns, which is the
    only bound an in-process body has.
    """
    header = section_title(step)
    started = time.monotonic()
    buffer = io.StringIO()
    try:
        if capture:
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
                code = step.run(context, tuple(arguments))
        else:
            code = step.run(context, tuple(arguments))
    # WHY TimeoutError first: it subclasses OSError, so the broader clause would
    # report an overrun as a step that could not start.
    except TimeoutError:
        return _overrun(step, timeout, started, header, reporter, capture)
    except OSError as error:
        raise RunnerError(f"cannot run step {step.number:02d}: {error}") from error
    seconds = time.monotonic() - started
    if bound_return and timeout is not None and seconds > timeout:
        return _overrun(step, timeout, started, header, reporter, capture)
    status = Status.PASS if code == 0 else Status.FAIL
    detail = "" if code == 0 else f"exited with status {code}"
    lines = tuple(buffer.getvalue().splitlines()) if capture else ()
    return (
        Outcome(step=step, status=status, detail=detail, seconds=seconds),
        Capture(header=header, lines=lines),
    )


def _overrun[ContextT](
    step: Step[ContextT],
    timeout: float | None,
    started: float,
    header: str,
    reporter: Reporter,
    capture: bool,
) -> tuple[Outcome[ContextT], Capture]:
    """Return the failure the shell runner reported for a step past its deadline."""
    seconds = time.monotonic() - started
    message = f"step {step.number:02d} exceeded its {timeout}s timeout"
    if capture:
        lines = (f"{reporter.command}: {message}",)
    else:
        # WHY stdout: check's step writes its own lines there and the shell
        # printed this message through the step's captured stream, not stderr.
        sys.stdout.write(message + "\n")
        lines = ()
    return (
        Outcome(step=step, status=Status.FAIL, detail=message, seconds=seconds),
        Capture(header=header, lines=lines),
    )


def _timeout_applies(scope: Scope, host: Host) -> bool:
    """Return whether a multiplier scoped to ``scope`` applies on ``host``."""
    return scope is Scope.ANY or host in _SCOPE_HOSTS[scope]

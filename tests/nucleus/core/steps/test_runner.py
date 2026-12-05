"""Behavioural tests for `nucleus.core.steps.runner`."""

import io
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from nucleus.core.context import Context
from nucleus.core.output import Palette, format_step_marker
from nucleus.core.platform_ import Host
from nucleus.core.roots import Roots
from nucleus.core.steps.registry import Mode, Scope, Step, register, registered
from nucleus.core.steps.runner import run, run_in_child

"""Public API of this test module (empty)."""
__all__ = ()

"""The escape byte an enabled style must produce, spelled once."""
ESC = "\x1b"

"""The step number of the module-level child probe, above any real step."""
_CHILD_NUMBER = 9001

"""The id the module-level child probe registers under."""
_CHILD_ID = "child-process-probe"

"""The step number of the module-level path probe, above any real step."""
_PATH_NUMBER = 9002

"""The id the module-level path probe registers under."""
_PATH_ID = "path-value-probe"

"""The step number of the module-level sleep probe, above any real step."""
_SLEEP_NUMBER = 9003

"""The id the module-level sleep probe registers under."""
_SLEEP_ID = "child-sleep-probe"

"""The seconds the sleep probe outlasts every deadline a test sets."""
_PROBE_SLEEP = 3.0

"""The step number of the module-level exit-code probe, above any real step."""
_EXIT_NUMBER = 9004

"""The id the module-level exit-code probe registers under."""
_EXIT_ID = "child-exit-code-probe"

"""The code the exit-code probe reports."""
_PROBE_EXIT_CODE = 3


@register(id=_CHILD_ID, number=_CHILD_NUMBER, name="Child process probe")
def _probe_child_process(context: Context) -> int:
    """Return 0 only when the step runs in a different process from its parent."""
    parent = context.require("parent_pid")
    if not isinstance(parent, int):
        raise TypeError("parent_pid must be an int")
    return 0 if os.getpid() != parent else 1


@register(id=_PATH_ID, number=_PATH_NUMBER, name="Path value probe")
def _probe_path_value(context: Context) -> int:
    """Return 0 only when the stored ``Path`` value arrives as a ``Path``."""
    value = context.require("stored_path")
    if not isinstance(value, Path):
        return 1
    return 0 if value == context.roots.user else 2


@register(id=_SLEEP_ID, number=_SLEEP_NUMBER, name="Child sleep probe")
def _probe_child_sleep(context: Context) -> int:
    """Sleep far past every deadline a test sets, so a kill is observable."""
    time.sleep(_PROBE_SLEEP)
    return 0


@register(id=_EXIT_ID, number=_EXIT_NUMBER, name="Child exit code probe")
def _probe_child_exit_code(context: Context) -> int:
    """Report a non-zero code so the parent must forward it verbatim."""
    return _PROBE_EXIT_CODE


def _succeed(context: Context) -> int:
    """Return success for a step that does nothing."""
    return 0


class _RecordingStream(io.StringIO):
    """A text buffer that counts how often the runner flushed it."""

    def __init__(self) -> None:
        """Start with no flush recorded."""
        super().__init__()
        self.flushes = 0

    def flush(self) -> None:
        """Count the flush instead of discarding it."""
        self.flushes += 1


def _sleep_past_the_deadline(context: Context) -> int:
    """Outlast the small deadline every timeout test sets."""
    time.sleep(0.12)
    return 0


def _step(
    *,
    number: int,
    id: str = "probe",
    name: str = "Probe",
    platform: Host | None = None,
    mode: Mode = Mode.ANY,
    timeout_multiplier: float = 1.0,
    timeout_scope: Scope = Scope.ANY,
    action: Callable[[Context], int] = _succeed,
) -> Step:
    """Return an unregistered step record for one execution test."""
    return Step(
        id=id,
        number=number,
        name=name,
        platform=platform,
        mode=mode,
        requires=None,
        timeout_multiplier=timeout_multiplier,
        timeout_scope=timeout_scope,
        run=action,
    )


@pytest.fixture
def context(tmp_path: Path) -> Context:
    """Return a macOS context rooted in ``tmp_path`` with no values."""
    return Context(
        host=Host.MACOS,
        roots=Roots(user=tmp_path, system=tmp_path),
        values={},
    )


def test_run_executes_steps_in_number_order(context: Context) -> None:
    """Execution follows the step number, not the order of the sequence."""
    visited: list[int] = []

    def visit_two(inner: Context) -> int:
        """Record the step numbered two."""
        visited.append(2)
        return 0

    def visit_one(inner: Context) -> int:
        """Record the step numbered one."""
        visited.append(1)
        return 0

    steps = [
        _step(number=2, id="two", action=visit_two),
        _step(number=1, id="one", action=visit_one),
    ]
    assert run(steps, context) == 0
    assert visited == [1, 2]


@pytest.mark.parametrize(
    ("declared", "selected", "runs"),
    [
        (None, Host.MACOS, True),
        (Host.MACOS, Host.MACOS, True),
        (Host.WINDOWS, Host.MACOS, False),
        (Host.MACOS, Host.WINDOWS, False),
    ],
)
def test_run_selects_by_platform(
    context: Context, declared: Host | None, selected: Host, runs: bool
) -> None:
    """A step runs on its own platform and on any platform, and nowhere else."""
    visited: list[str] = []

    def record(inner: Context) -> int:
        """Record that the step ran."""
        visited.append("ran")
        return 0

    steps = [_step(number=1, platform=declared, action=record)]
    assert run(steps, context, platform=selected) == 0
    assert (visited == ["ran"]) is runs


def test_run_defaults_the_platform_to_the_context_host(tmp_path: Path) -> None:
    """Omitting ``platform`` selects the host the context carries."""
    visited: list[str] = []

    def record(inner: Context) -> int:
        """Record that the step ran."""
        visited.append("ran")
        return 0

    context = Context(
        host=Host.WINDOWS,
        roots=Roots(user=tmp_path, system=tmp_path),
        values={},
    )
    steps = [_step(number=1, platform=Host.WINDOWS, action=record)]
    assert run(steps, context) == 0
    assert visited == ["ran"]


@pytest.mark.parametrize(
    ("declared", "selected", "runs"),
    [
        (Mode.SCOPED, Mode.SCOPED, True),
        (Mode.SCOPED, Mode.FULL, False),
        (Mode.FULL, Mode.FULL, True),
        (Mode.FULL, Mode.SCOPED, False),
        (Mode.ANY, Mode.FULL, True),
        (Mode.ANY, Mode.SCOPED, True),
        (Mode.SCOPED, Mode.ANY, False),
        (Mode.FULL, Mode.ANY, False),
    ],
)
def test_run_selects_by_mode(
    context: Context, declared: Mode, selected: Mode, runs: bool
) -> None:
    """A step runs in every mode, in its own mode, and never in the other one."""
    visited: list[str] = []

    def record(inner: Context) -> int:
        """Record that the step ran."""
        visited.append("ran")
        return 0

    steps = [_step(number=1, mode=declared, action=record)]
    assert run(steps, context, mode=selected) == 0
    assert (visited == ["ran"]) is runs


def test_run_returns_the_first_failure_and_stops(context: Context) -> None:
    """A non-zero code ends the run before any later step starts."""
    visited: list[str] = []

    def fail(inner: Context) -> int:
        """Record the failing step and report its code."""
        visited.append("fail")
        return 7

    def never(inner: Context) -> int:
        """Record a step that must never start."""
        visited.append("never")
        return 0

    steps = [
        _step(number=1, id="fail", action=fail),
        _step(number=2, id="never", action=never),
    ]
    assert run(steps, context) == 7
    assert visited == ["fail"]


def test_run_reports_a_failure_as_an_f1_error_line(
    context: Context,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure names the step and its code in one F1 error line on stderr."""
    monkeypatch.setenv("NO_COLOR", "1")

    def fail(inner: Context) -> int:
        """Report exit code five."""
        return 5

    run([_step(number=1, id="failing-probe", action=fail)], context)
    assert "failing-probe: error: exited with status 5" in capsys.readouterr().err


def test_run_prints_the_f2_marker_for_each_step(
    context: Context,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every executed step announces itself with a zero-padded F2 marker."""
    monkeypatch.setenv("NO_COLOR", "1")
    steps = [_step(number=7, name="Seventh", action=_succeed)]
    assert run(steps, context) == 0
    assert capsys.readouterr().out == "[step 07] Seventh\n"


def test_run_flushes_the_marker_before_the_step_runs(
    context: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marker is flushed, so a failure line cannot precede it in a capture."""
    stream = _RecordingStream()
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setenv("NO_COLOR", "1")

    def fail(inner: Context) -> int:
        """Report exit code one."""
        return 1

    run([_step(number=1, action=fail)], context)
    assert stream.flushes == 1


def test_format_step_marker_pads_and_paints_only_the_marker() -> None:
    """The marker is two digits wide and dim, and the content follows plain."""
    plain = Palette(stdout_enabled=False, stderr_enabled=False)
    painted = Palette(stdout_enabled=True, stderr_enabled=True)
    assert format_step_marker(7, "Seventh", paint=plain) == "[step 07] Seventh"
    assert format_step_marker(7, "Seventh", paint=painted) == (
        f"{ESC}[2m[step 07]{ESC}[0m Seventh"
    )


def test_run_raises_timeout_naming_the_step(context: Context) -> None:
    """A step that outruns its deadline fails the run instead of reporting success."""
    with pytest.raises(TimeoutError, match="slow"):
        run(
            [_step(number=1, id="slow", action=_sleep_past_the_deadline)],
            context,
            base_timeout=0.1,
        )


def test_timeout_multiplier_extends_the_deadline_inside_its_scope(
    context: Context,
) -> None:
    """A 3.6x multiplier on ``any`` turns a 0.1 s base into a 0.36 s deadline."""
    steps = [
        _step(
            number=1,
            id="slow",
            timeout_multiplier=3.6,
            timeout_scope=Scope.ANY,
            action=_sleep_past_the_deadline,
        )
    ]
    assert run(steps, context, base_timeout=0.1, platform=Host.MACOS) == 0


def test_timeout_multiplier_is_ignored_outside_its_scope(context: Context) -> None:
    """A Linux-scoped multiplier leaves a macOS run at the base deadline."""
    steps = [
        _step(
            number=1,
            id="slow",
            timeout_multiplier=3.6,
            timeout_scope=Scope.LINUX,
            action=_sleep_past_the_deadline,
        )
    ]
    with pytest.raises(TimeoutError, match="slow"):
        run(steps, context, base_timeout=0.1, platform=Host.MACOS)


def test_zero_base_timeout_means_no_limit(context: Context) -> None:
    """A zero base timeout disables the deadline even for a step that sleeps."""
    steps = [_step(number=1, action=_sleep_past_the_deadline)]
    assert run(steps, context, base_timeout=0) == 0


def test_run_in_child_observes_a_different_process(
    context: Context, tmp_path: Path
) -> None:
    """The step sees a pid that is not the parent's, which makes a hang killable."""
    child_context = Context(
        host=Host.MACOS,
        roots=Roots(user=tmp_path, system=tmp_path),
        values={"parent_pid": os.getpid()},
    )
    step = next(item for item in registered() if item.id == _CHILD_ID)
    assert run_in_child(step, child_context) == 0


def test_child_process_probe_discriminates_on_the_pid(tmp_path: Path) -> None:
    """The probe fails when the step's own pid is the recorded parent pid."""
    context = Context(
        host=Host.MACOS,
        roots=Roots(user=tmp_path, system=tmp_path),
        values={"parent_pid": os.getpid()},
    )
    assert _probe_child_process(context) == 1


def test_run_in_child_preserves_a_path_value(tmp_path: Path) -> None:
    """A ``Path`` context value reaches the child as a ``Path``, not as a string."""
    context = Context(
        host=Host.MACOS,
        roots=Roots(user=tmp_path, system=tmp_path),
        values={"stored_path": tmp_path},
    )
    step = next(item for item in registered() if item.id == _PATH_ID)
    assert run_in_child(step, context) == 0


def test_run_in_child_returns_the_childs_own_exit_code(context: Context) -> None:
    """A child that finishes inside its deadline reports its own code."""
    step = next(item for item in registered() if item.id == _EXIT_ID)
    assert run_in_child(step, context, timeout=30) == _PROBE_EXIT_CODE


def test_run_in_child_kills_a_child_that_overruns_its_timeout(
    context: Context,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An overrunning child returns 124 after an F1 line naming step and timeout."""
    monkeypatch.setenv("NO_COLOR", "1")
    step = next(item for item in registered() if item.id == _SLEEP_ID)
    started = time.monotonic()
    code = run_in_child(step, context, timeout=0.2)
    elapsed = time.monotonic() - started
    assert code == 124
    assert elapsed < 2.0
    error = capsys.readouterr().err
    assert f"{_SLEEP_ID}: error: exceeded its 0.2s timeout" in error


def test_run_turns_a_raising_step_into_one_failed_step(
    context: Context,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A raising step becomes exit code one with an F1 line, and stops the run."""
    monkeypatch.setenv("NO_COLOR", "1")
    visited: list[str] = []

    def boom(inner: Context) -> int:
        """Record the raising step, then fail."""
        visited.append("boom")
        raise RuntimeError("exploded")

    def never(inner: Context) -> int:
        """Record a step that must never start."""
        visited.append("never")
        return 0

    steps = [
        _step(number=1, id="raising-probe", action=boom),
        _step(number=2, id="never", action=never),
    ]
    assert run(steps, context) == 1
    assert visited == ["boom"]
    error = capsys.readouterr().err
    assert "raising-probe: error: raised RuntimeError: exploded" in error


def test_run_lets_an_interrupt_through(context: Context) -> None:
    """A step that interrupts the process is not turned into a failed step."""

    def interrupt(inner: Context) -> int:
        """Raise an interrupt the runner must not catch."""
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run([_step(number=1, action=interrupt)], context)
